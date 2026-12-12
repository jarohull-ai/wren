"""Generate the S5 blind-modes test fixtures.

Pure PIL + qrcode + python-barcode (sandbox-only generation
tools — the product code never imports them). Run once; the
PNGs live in tests/fixtures/ and the tests decode them with
tesseract / OpenCV only.
"""
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def text_image(lines, path, size=44, width=900, pad=40,
               font_path=FONT, fg="black", bg="white"):
    font = ImageFont.truetype(font_path, size)
    height = pad * 2 + len(lines) * (size + 18)
    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)
    y = pad
    for line in lines:
        draw.text((pad, y), line, fill=fg, font=font)
        y += size + 18
    img.save(path)
    return path


# 1. Clear text — tesseract should read this at high confidence.
text_image(["Hello world"], HERE + "/hello.png", size=64)

# 2. Medicine label — a safety token ("2") the gate must check.
text_image(["Take 2 tablets", "twice a day"],
           HERE + "/medicine.png", size=56)

# 3. Two blocks, for the page mode (paragraph gap between them).
text_image(["The quick brown fox", "jumps over the lazy dog",
            "", "Pack my box with", "five dozen liquor jugs"],
           HERE + "/page.png", size=48)

# 4. Blurry / low-contrast — the low-confidence case. Rendered
#    small and grey, then blurred, so tesseract struggles.
text_image(["Hello world", "this is small print"],
           HERE + "/blurry.png", size=20, width=500,
           fg="#777777")
blur = Image.open(HERE + "/blurry.png")
blur = blur.filter(ImageFilter.GaussianBlur(radius=2.4))
blur = blur.resize((200, blur.height // 2))
blur.save(HERE + "/blurry.png")

# 5. Red square on white — colour find + colours mode.
img = Image.new("RGB", (400, 300), "white")
draw = ImageDraw.Draw(img)
draw.rectangle([40, 40, 180, 180], fill=(220, 30, 30))
img.save(HERE + "/colours.png")

# 6. QR code — decoded text is a fact, nothing more.
import qrcode  # noqa: E402
qr = qrcode.QRCode(border=4)
qr.add_data("https://example.com/product/12345")
qr.make()
qr.make_image(fill_color="black", back_color="white").save(
    HERE + "/qr.png")

# 7. EAN-13 barcode — the retail code shape OpenCV's barcode
#    detector reads (Code 39 is not in its list, so the fixture
#    uses the code a shop label actually carries).
import barcode  # noqa: E402
from barcode.writer import ImageWriter  # noqa: E402
ean = barcode.get("ean13", "590123412345", writer=ImageWriter())
ean.save(HERE + "/barcode")
os.rename(HERE + "/barcode.png", HERE + "/barcode.png")

print("fixtures written:", sorted(os.listdir(HERE)))
