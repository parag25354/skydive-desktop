"""Render the README header with Pillow and Fedora's DejaVu fonts."""
from pathlib import Path
import math
from random import Random
from PIL import Image, ImageDraw, ImageFont

rng = Random(44)
scale = 3
width, height = 1400, 365
canvas = Image.new("RGB", (width * scale, height * scale))
draw = ImageDraw.Draw(canvas)
mint = "#82f4cf"
lavender = "#b899ff"
night = "#0c101e"


def points(coords):
    return [(int(x*scale), int(y*scale)) for x,y in coords]


def stroke(coords, color, size=1):
    draw.line(points(coords), fill=color, width=round(size*scale), joint="curve")


def polygon(coords, color):
    draw.polygon(points(coords), color)


def ellipse(x, y, r, color):
    draw.ellipse(points([(x-r,y-r), (x+r,y+r)]),fill=color)


def star(x, y, radius, color):
    polygon([(x+math.cos(i*math.pi/4)*radius*(.25 if i%2 else 1),
              y+math.sin(i*math.pi/4)*radius*(.25 if i%2 else 1)) for i in range(8)], color)


for y in range(height * scale):
    t = (y/(height*scale))**1.8
    rgb = (int(9+91*t), int(11+46*t), int(23+144*t))
    draw.line([(0,y),(canvas.width,y)], fill=rgb)
for _ in range(310):
    x,y = rng.randrange(width),rng.randrange(300)
    if 395 < x < 1015 and 58 < y < 270:
        continue
    ellipse(x,y,rng.uniform(.4,1.32),rng.choice(("#7181ad","#8985bc","#c4c9fe","#534c80")))
for x,y,size in [(78,96,7),(325,142,9),(465,61,4),(921,76,7),(1109,139,8),(1338,60,6),(610,266,5)]:
    star(x,y,size,mint if x%2 else "#e8deff")
for x,y,length in [(147,151,150),(1174,27,128),(272,64,71),(1153,192,85)]:
    for step in range(length):
        f=step/length
        c=tuple(int(a+(b-a)*f**2) for a,b in zip((21,22,51),(165,220,232)))
        stroke([(x-step,y+.46*step),(x-step-1,y+.46*(step+1))],c,1.35)
    ellipse(x-length,y+.46*length,2,"#d2e7ff")
ellipse(1194,89,42,"#eee1ff")
ellipse(1176,72,43,"#141631")
for i in range(4):
    step=62-6*i
    path=[]
    for x in range(-step,width+step,step):
        edge=abs(x-width/2)/(width/2)
        y=301+31*i-143*edge**1.6 +rng.randint(-23,22)
        path.append((x,y))
    color=("#594393","#372c6c","#201f46","#0d1022")[i]
    polygon(path+[(width+step,410),(-step,410)],color)
    stroke(path,("#9363c5","#654b9c","#45337e","#312a55")[i],1.3)
for x,y,r in [(100,287,7),(357,242,6),(1290,223,5),(1113,271,5),(844,326,4)]:
    star(x,y,r,"#c7adff")

# Draw a parachute carrying the desktop pointer.
cx, top = 488, 94
for dx in (-85,-33,33,85):
    stroke([(cx+dx,top+76),(cx+5,top+140)],"#cebaff",3)
for dx in range(-88,88):
    h=math.sqrt(1-(dx/88)**2)
    chord=math.sqrt(max(0,1-((dx%44-22)/22)**2))
    lower=top+84-14*chord
    stroke([(cx+dx,top+82*(1-h)),(cx+dx,lower)],mint,1.4)
for sign in (-1,1):
    a=[(cx+sign*(43+45*t),top+82*(1-math.sqrt(1-((43+45*t)/88)**2))) for t in [i/90 for i in range(91)]]
    polygon(a+[(cx+sign*87,top+80),(cx+sign*63,top+69),(cx+sign*44,top+83)],"#38bda5")
    curve=[(cx+sign*44*(1-(1-t)**2),top+82*t) for t in [i/40 for i in range(41)]]
    stroke(curve,"#162d40",3)
stroke([(cx,top),(cx,top+84)],"#162d40",3)
poly=[(cx-13,top+107),(cx+40,top+133),(cx+17,top+141),(cx+32,top+166),
      (cx+18,top+173),(cx+5,top+148),(cx-10,top+166)]
polygon(poly,"#f7fffe")
stroke(poly+[poly[0]],night,4)

fontdir=Path('/usr/share/fonts/dejavu-sans-fonts')
large=ImageFont.truetype(str(fontdir/'DejaVuSans-Bold.ttf'),106*scale)
small=ImageFont.truetype(str(fontdir/'DejaVuSans.ttf'),26*scale)
draw.text((601*scale,164*scale),"Skydive",font=large,fill="#fcfbff",anchor="lm",stroke_width=scale)
draw.text((610*scale,244*scale),"Codex Desktop on Linux",font=small,fill="#cfc8f5",anchor="lm")
canvas.resize((width*2,height*2),Image.Resampling.LANCZOS).save(Path(__file__).with_name("skydive.png"),optimize=True)
