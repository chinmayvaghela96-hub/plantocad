"""Draws the program's icon: a small plan with a door. python installer/icon.py"""

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
SIZE, DARK, BLUE = 1024, "#1d2733", "#6aa5ff"

image = Image.new("RGBA", (SIZE, SIZE))
d = ImageDraw.Draw(image)
d.rounded_rectangle((32, 32, 992, 992), 200, fill=DARK)
d.rectangle((230, 230, 794, 794), outline="white", width=60)
d.rectangle((490, 230, 550, 480), fill="white")
d.rectangle((230, 560, 420, 620), fill="white")
d.rectangle((560, 730, 730, 798), fill=DARK)  # the door opening
d.arc((390, 590, 730, 930), 270, 360, fill=BLUE, width=34)
d.rectangle((543, 590, 577, 764), fill=BLUE)
small = image.resize((256, 256), Image.LANCZOS)
small.save(HERE / "plan2cad.ico", sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
small.resize((64, 64), Image.LANCZOS).save(HERE.parent / "plan2cad" / "static" / "icon.png")
