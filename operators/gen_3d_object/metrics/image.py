"""Image preparation shared by perceptual measurements and visual evidence."""
from PIL import Image


def rgb_composite(image, background=(196, 202, 209)):
    im = Image.open(image) if not isinstance(image, Image.Image) else image
    im = im.convert('RGBA')
    bg = Image.new('RGBA', im.size, tuple(map(int, background)) + (255,))
    return Image.alpha_composite(bg, im).convert('RGB')
