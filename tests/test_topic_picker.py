"""Offline regression for /chats and the hand-off to the existing sync job."""
import asyncio
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from app import topic_sync as sync
from app.topics import TopicStore


def buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


class TopicPickerTest(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = TopicStore(str(Path(directory.name) / "topics.json"))
        self.store.set_topic(-11, -100111, 53, "Bound")
        self.snapshot = {
            "_listed_ids": list(range(-12, 0)),
            "chats": [{"id": -i, "title": f"Чат {i:02}", "type": "CHAT"} for i in range(1, 14)],
        }
        self.client = NS(
            is_connected=True, chat_menu_session=object(), resolver=MagicMock(),
            settings=NS(chat_routes={"-2": -100222}, tg_chat_id="-100111"),
            _bridged_chat=lambda cid: cid != -12,
            refresh_chats=AsyncMock(return_value=(self.snapshot, True)),
        )
        self.reply = AsyncMock(return_value=NS(message_id=24))
        self.query = NS(message=NS(message_id=24), answer=AsyncMock(), edit_message_text=AsyncMock())
        self.update = NS(
            message=NS(reply_text=self.reply), effective_chat=NS(id=-100111),
            effective_user=NS(id=7, is_bot=False), callback_query=self.query,
        )
        self.jobs = []
        self.ctx = NS(
            args=[], user_data={}, bot=NS(create_forum_topic=AsyncMock(return_value=NS(message_thread_id=8))),
            bot_data={"allowed_user_ids": {7, 8}, "supergroup_id": -100111,
                      "max_client": self.client, "topic_store": self.store},
            application=NS(create_task=lambda coro, **kw: self.jobs.append(asyncio.create_task(coro))),
        )

    async def open(self, *args):
        self.ctx.args = list(args)
        await sync.chats(self.update, self.ctx)
        await self.jobs.pop()
        return buttons(self.reply.await_args.kwargs["reply_markup"])

    async def click(self, data):
        self.query.data = data
        handler = sync.callback if data.startswith("tsync:") else sync.choose
        await handler(self.update, self.ctx)

    async def select(self):
        first = await self.open("чАТ", "02")
        await self.click(first[0].callback_data)
        return buttons(self.query.edit_message_text.await_args.kwargs["reply_markup"])

    async def test_one_routed_topic_only_after_second_confirmation(self):
        confirm = await self.select()
        state = self.ctx.bot_data[sync.KEY]
        self.assertEqual(state["plan"], [(-2, -100222, "Чат 02")])
        self.assertIn("-100222", self.query.edit_message_text.await_args.args[0])
        self.assertFalse(self.jobs)
        self.ctx.bot.create_forum_topic.assert_not_awaited()
        self.query.message.message_id += 1
        await self.click(confirm[0].callback_data)
        self.assertFalse(self.jobs)
        self.query.message.message_id -= 1
        with patch("app.tg_handler.post_topic_intro", new=AsyncMock(return_value=True)) as intro:
            await self.click(confirm[0].callback_data)
            await self.click(confirm[0].callback_data)
            await asyncio.gather(*self.jobs)
            self.assertEqual(len(self.jobs), 1)
            intro.assert_awaited_once_with(self.ctx.bot, -100222, self.client, -2, 8, strict_peer=True)
        self.assertEqual(self.client.refresh_chats.await_count, 2)
        self.client.refresh_chats.assert_awaited_with(strict=True)
        self.ctx.bot.create_forum_topic.assert_awaited_once()
        self.assertEqual(self.store.chat_for_topic(-100222, 8), -2)
        self.assertEqual(self.store.chat_for_topic(-100111, 53), -11)
        self.assertNotIn(sync.KEY, self.ctx.bot_data)

    async def test_only_listed_missing_and_allowed_chats_on_each_page(self):
        page = await self.open()
        self.assertEqual(len(page), 10)
        self.assertTrue(all(len(b.callback_data.encode()) <= 64 for b in page))
        self.assertTrue(all("Чат" not in b.callback_data for b in page))
        await self.click(page[-2].callback_data)
        second = buttons(self.query.edit_message_text.await_args.kwargs["reply_markup"])
        self.assertEqual([b.text for b in second[:2]], ["Чат 09 · -9", "Чат 10 · -10"])
        self.assertEqual(len(second), 4)
        await self.click(page[0].callback_data)
        self.assertNotIn(sync.KEY, self.ctx.bot_data)
        await self.click(second[-2].callback_data)
        prev = buttons(self.query.edit_message_text.await_args.kwargs["reply_markup"])
        self.assertEqual(prev[0].text, page[0].text)
        self.assertNotEqual(prev[0].callback_data, page[0].callback_data)
        await self.click(prev[-1].callback_data)
        await self.click(prev[0].callback_data)
        self.assertNotIn(sync.MENU_KEY, self.ctx.user_data)
        self.assertNotIn(sync.KEY, self.ctx.bot_data)

    async def test_denies_invalid_acl_group_and_bot_before_refresh(self):
        for uid, group, bot in [(9, -100111, False), (7, -100222, False), (7, -100111, True)]:
            self.update.effective_user = NS(id=uid, is_bot=bot)
            self.update.effective_chat.id = group
            await sync.chats(self.update, self.ctx)
        self.client.refresh_chats.assert_not_awaited()
        self.reply.assert_not_awaited()

    async def test_only_owner_original_message_and_current_page_can_select(self):
        page = await self.open()
        token = self.ctx.user_data[sync.MENU_KEY]["token"]
        for action in ("-1", "8", "000", "go", "prev", "x:y"):
            await self.click(f"tpick:{action}:{token}")
        self.update.effective_user.id = 8
        await self.click(page[0].callback_data)
        self.update.effective_user.id = 7
        self.query.message.message_id = 25
        await self.click(page[0].callback_data)
        self.query.message.message_id = 24
        self.ctx.user_data[sync.MENU_KEY]["until"] = time.monotonic() - 1
        await self.click(page[0].callback_data)
        self.query.edit_message_text.assert_not_awaited()
        self.assertNotIn(sync.KEY, self.ctx.bot_data)

    async def test_partial_refresh_drops_previous_menu(self):
        page = await self.open()
        self.client.refresh_chats.return_value = (self.snapshot, False)
        await sync.chats(self.update, self.ctx)
        await self.jobs.pop()
        await self.click(page[0].callback_data)
        self.assertNotIn(sync.MENU_KEY, self.ctx.user_data)
        self.assertFalse(self.jobs)

    async def test_slow_load_does_not_block_updates_or_start_a_second_listing(self):
        gate = asyncio.Event()

        async def slow(**kwargs):
            await gate.wait()
            return self.snapshot, True

        self.client.refresh_chats.side_effect = slow
        await asyncio.wait_for(sync.chats(self.update, self.ctx), 1)
        await sync.chats(self.update, self.ctx)
        self.assertEqual(len(self.jobs), 1)
        self.client.chat_menu_session = object()
        gate.set()
        await self.jobs.pop()
        self.client.refresh_chats.assert_awaited_once()
        self.assertNotIn(sync.MENU_KEY, self.ctx.user_data)
        self.assertNotIn(sync.LOADING_KEY, self.ctx.user_data)

    async def test_failed_edit_never_arms_a_confirmation(self):
        page = await self.open()
        self.query.edit_message_text.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            await self.click(page[0].callback_data)
        self.assertNotIn(sync.KEY, self.ctx.bot_data)
        self.assertFalse(self.jobs)

    async def test_reconnect_invalidates_selection_and_confirmation(self):
        page = await self.open()
        self.client.chat_menu_session = object()
        await self.click(page[0].callback_data)
        self.assertNotIn(sync.KEY, self.ctx.bot_data)
        confirm = await self.select()
        self.client.chat_menu_session = object()
        await self.click(confirm[0].callback_data)
        self.assertNotIn(sync.KEY, self.ctx.bot_data)
        self.assertFalse(self.jobs)

    async def test_existing_bulk_preview_is_preserved(self):
        await sync.command(self.update, self.ctx)
        existing = self.ctx.bot_data[sync.KEY]
        page = await self.open("-2")
        await self.click(page[0].callback_data)
        self.assertIs(self.ctx.bot_data[sync.KEY], existing)
        self.assertFalse(self.jobs)

    async def test_cancel_confirmation_blocks_replay(self):
        confirm = await self.select()
        await self.click(confirm[1].callback_data)
        await self.click(confirm[0].callback_data)
        self.assertNotIn(sync.KEY, self.ctx.bot_data)
        self.assertFalse(self.jobs)

    async def test_reopening_picker_invalidates_previous_confirmation(self):
        old = await self.select()
        await self.open("Чат")
        await self.click(old[0].callback_data)
        self.assertNotIn(sync.KEY, self.ctx.bot_data)
        self.assertFalse(self.jobs)

    async def test_changed_route_or_title_reconnect_partial_or_already_bound(self):
        for change in ("route", "title", "reconnect", "partial", "bound"):
            with self.subTest(change=change):
                self.client.refresh_chats.side_effect = None
                self.client.settings.chat_routes["-2"] = -100222
                self.snapshot["chats"][1]["title"] = "Чат 02"
                confirm = await self.select()

                async def refresh(**kwargs):
                    if change == "route":
                        self.client.settings.chat_routes["-2"] = -100333
                    if change == "title":
                        self.snapshot["chats"][1]["title"] = "Renamed"
                    if change == "reconnect":
                        self.client.chat_menu_session = object()
                    if change == "bound":
                        self.store.set_topic(-2, -100222, 9, "Bound")
                    return self.snapshot, change != "partial"

                self.client.refresh_chats.side_effect = refresh
                await self.click(confirm[0].callback_data)
                await asyncio.gather(*self.jobs)
                self.ctx.bot.create_forum_topic.assert_not_awaited()
                self.assertNotIn(sync.KEY, self.ctx.bot_data)
