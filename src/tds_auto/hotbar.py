"""Verify the observed tower-price anchors before sending any hotbar key."""
from pathlib import Path
from dataclasses import dataclass
import numpy as np
from PIL import Image,ImageOps
from .observer import overlap
from .resources import LocalOCR,parse_cash

BOXES=((733,947,797,973),(833,947,898,973))


def green_ink(image,min_green=110):
    red, green, blue = np.moveaxis(np.asarray(image.convert('RGB')), -1, 0)
    matches = (green > min_green) & (green > red * 1.35) & (green > blue * 1.2)
    return Image.fromarray(matches.astype(np.uint8) * 255)


@dataclass(frozen=True)
class Hotbar:
    valid: bool
    price: int | None = None


def read_hotbar(frame,slot=1):
    if frame.size!=(1920,991):
        return Hotbar(False)
    folder=Path(__file__).resolve().parents[2]/'assets/ui_2191'
    if slot==1:
        crop=frame.crop((733,947,798,973))
        ocr=LocalOCR()
        price_ink=green_ink(crop)
        values=[ocr.read(sample) for sample in (crop,price_ink,ImageOps.invert(crop.convert('RGB')))]
        parsed=[parse_cash(value) for value in values if value.startswith('$')]
        agreed={value for value in parsed if value is not None and parsed.count(value)>=2}
        price=next(iter(agreed)) if len(agreed)==1 else None
        # A wide raw/inverted consensus can share the same gold-border
        # artifact. A complete conflicting green quote requires the existing
        # independent tight and full-height checks, never a majority vote.
        masked = parse_cash(values[1]) if values[1].startswith('$') else None
        if price is None or (masked is not None and masked != price):
            price = None
            # A bright equipped-slot border can clip the default reads.
            # Check two bounded alternatives and reject any conflicting quote.
            tight = frame.crop((733, 947, 790, 973)).convert('RGB')
            inverted = ocr.read(ImageOps.invert(tight))
            # The existing complete green mask and independently bounded
            # inverse can already agree. Do not require another color crop
            # when neither clips green digits and no valid quote conflicts.
            quote = parse_cash(inverted) if inverted.startswith('$') else None
            if (quote is not None and values[1] == inverted
                    and all(value in (None, quote) for value in parsed)
                    and price_ink.crop((55, 0, crop.width, crop.height)).getbbox() is None):
                price = quote
            else:
                for box in ((730, 944, 788, 974), (730, 946, 788, 973), (729, 945, 789, 974)):
                    full_height = ocr.read(frame.crop(box))
                    if full_height.startswith('$') and parse_cash(full_height) is not None:
                        break
                if full_height == inverted and full_height.startswith('$'):
                    quote = parse_cash(full_height)
                    if quote is not None and all(value in (None, quote) for value in parsed):
                        price = quote
                    elif (quote is not None and values[1] == full_height
                          and price_ink.crop((55, 0, crop.width, crop.height)).getbbox() is None):
                        # Every green price glyph is inside both tight reads.
                        # A wider-only disagreement can include the gold border.
                        price = quote
        # Price lettering is bright green; dim terrain through transparent empty
        # slots is not an equipped tower. Keep the extra-price rejection.
        empty = all(
            green_ink(frame.crop((733 + i * 100, 947, 798 + i * 100, 973)),
                      min_green=180).histogram()[255] < 10
            for i in range(1, 5)
        )
        return Hotbar(price is not None and empty,price)
    if slot!=2:
        return Hotbar(False)
    # Historical slot-2 diagnostic profile, never the new lobby baseline.
    for index,box in enumerate(BOXES):
        with Image.open(folder/f'hotbar_price_{index}.png') as template:
            if overlap(green_ink(frame.crop(box)),green_ink(template))<0.90:
                return Hotbar(False)
    return Hotbar(True,250)


def tower_hotbar(frame,slot=1):
    return read_hotbar(frame,slot).valid
