"""Bake the repeating warning strip. Runtime Kit only needs the RGBA asset."""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def bake():
    w, h = 2048, 640
    # The upper and lower rails are separate geometry. Only their soft
    # falloff belongs on the translucent wall, so it never crosses the type.
    y = np.linspace(0.,1.,h)[:,None]
    alpha = .10+.07*y+.39*np.exp(-(np.minimum(y,1-y)/.10)**2)
    rgba = np.empty((h,w,4),dtype=np.uint8)
    rgba[:,:,:3] = (209,12,16)
    rgba[:,:,3] = np.rint(255*alpha)
    strip = Image.fromarray(rgba)
    draw = ImageDraw.Draw(strip)
    font = ImageFont.truetype('msyhbd.ttc', 264)
    center = 260
    for i, char in enumerate('禁止驶入'):
        x = w/2+(i-1.5)*300
        left,top,right,bottom = font.getbbox(char)
        draw.text((x-(left+right)/2,center-(top+bottom)/2),char,font=font,
                  fill=(255,252,242,255),stroke_width=15,stroke_fill=(74,2,6,255))
    strip.save(Path(__file__).resolve().parents[1]/'assets/ui/geofence.png',optimize=True)


if __name__=='__main__':
    bake()
