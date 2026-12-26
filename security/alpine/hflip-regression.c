/* Regression for the odd-width Bayer horizontal-flip backport. Synthetic pixels only. */
#include <stdio.h>
#include <libavfilter/avfilter.h>
#include <libavfilter/buffersink.h>
#include <libavfilter/buffersrc.h>
#include <libavutil/frame.h>
#include <libavutil/pixfmt.h>

static int check_width(int width)
{
    AVFilterGraph *graph = avfilter_graph_alloc();
    AVFilterContext *source = NULL, *flip = NULL, *sink = NULL;
    AVFrame *input = av_frame_alloc(), *output = av_frame_alloc();
    char args[128];
    int success = 0;
    if (!graph || !input || !output)
        goto done;
    graph->nb_threads = 1;
    snprintf(args, sizeof(args), "video_size=%dx2:pix_fmt=%d:time_base=1/25:pixel_aspect=1/1",
             width, AV_PIX_FMT_BAYER_BGGR8);
    if (avfilter_graph_create_filter(&source, avfilter_get_by_name("buffer"), "in", args, NULL, graph) < 0 ||
        avfilter_graph_create_filter(&flip, avfilter_get_by_name("hflip"), "flip", NULL, NULL, graph) < 0 ||
        avfilter_graph_create_filter(&sink, avfilter_get_by_name("buffersink"), "out", NULL, NULL, graph) < 0 ||
        avfilter_link(source, 0, flip, 0) < 0 || avfilter_link(flip, 0, sink, 0) < 0 ||
        avfilter_graph_config(graph, NULL) < 0)
        goto done;
    input->format = AV_PIX_FMT_BAYER_BGGR8;
    input->width = width;
    input->height = 2;
    input->pts = 0;
    if (av_frame_get_buffer(input, 32) < 0)
        goto done;
    for (int y = 0; y < 2; y++)
        for (int x = 0; x < width; x++)
            input->data[0][y * input->linesize[0] + x] = 50 + 10 * y + x;
    if (av_buffersrc_add_frame_flags(source, input, 0) < 0 ||
        av_buffersink_get_frame(sink, output) < 0 ||
        output->width != width || output->height != 2)
        goto done;
    for (int y = 0; y < 2; y++)
        for (int x = 0; x < width; x++)
            if (output->data[0][y * output->linesize[0] + x] != 50 + 10 * y + width - 1 - x)
                goto done;
    success = 1;
done:
    av_frame_free(&output);
    av_frame_free(&input);
    avfilter_graph_free(&graph);
    return success;
}

int main(void)
{
    if (!check_width(1) || !check_width(3)) {
        fputs("FAIL: odd-width Bayer hflip\n", stderr);
        return 1;
    }
    puts("PASS: odd-width Bayer hflip (1 and 3 pixels)");
    return 0;
}
