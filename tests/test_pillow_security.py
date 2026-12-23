"""Regression for the upstream Pillow security backport in the Docker build."""
import subprocess
import sys

import pytest


@pytest.mark.parametrize(("operator", "expected"), [("/", -2147483648), ("%", 0)])
def test_pillow_imagemath_int32_overflow(operator, expected):
    # A hardware exception must fail this test, not kill the pytest process.
    code = """
from PIL import Image, ImageMath
import operator
a = Image.new("I", (1, 1), -(2**31))
b = Image.new("I", (1, 1), -1)
operation = {"/": operator.truediv, "%": operator.mod}[sys.argv[1]]
result = ImageMath.lambda_eval(lambda args: operation(args["a"], args["b"]), a=a, b=b)
assert result.getpixel((0, 0)) == int(sys.argv[2])
"""
    result = subprocess.run(
        [sys.executable, "-c", "import sys\n" + code, operator, str(expected)],
        capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
