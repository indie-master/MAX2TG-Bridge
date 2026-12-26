"""Regression for the patched Pillow installed in the exact runtime image."""
import operator
from PIL import Image, ImageMath

a = Image.new("I", (1, 1), -(2**31))
b = Image.new("I", (1, 1), -1)
for op, expected in ((operator.truediv, -(2**31)), (operator.mod, 0)):
    result = ImageMath.lambda_eval(lambda args: op(args["a"], args["b"]), a=a, b=b)
    if result.getpixel((0, 0)) != expected:
        raise RuntimeError("Pillow integer arithmetic regression")
print("PASS: Pillow CVE-2026-137940 division and modulo")
