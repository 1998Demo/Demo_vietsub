"""Personal identity for DM Tool. No external graphics package required."""
import json
import math
import re
from pathlib import Path

BASE=Path(__file__).resolve().parent/'brand'
DEFAULT={'name':'DM TOOL','tagline':'AI  VIDEO  STUDIO','hotline':'0899 360 678','accent':'#ff204e'}

def read(base=BASE):
    d=DEFAULT.copy()
    try:
        data=json.loads((base/'identity.json').read_text(encoding='utf-8-sig'))
        if isinstance(data,dict):
            for key,n in [('name',24),('tagline',35),('hotline',22)]:
                value=data.get(key)
                if isinstance(value,str) and value.strip():
                    d[key]=' '.join(value.split())[:n]
            if re.fullmatch('#[0-9A-Fa-f]{6}',str(data.get('accent',''))):
                d['accent']=data['accent']
    except (OSError,ValueError):
        pass
    return d

def png(master,path=BASE/'logo.png'):
    import tkinter as tk
    try:
        with path.open('rb') as f:
            head=f.read(24)
        if len(head)!=24 or head[:8]!=b'\x89PNG\r\n\x1a\n':return None
        if max(int.from_bytes(head[i:i+4],'big') for i in (16,20))>2048:return None
        im=tk.PhotoImage(master=master,file=str(path),format='png')
        scale=max(1,math.ceil(im.width()/108),math.ceil(im.height()/84))
        return im.subsample(scale,scale) if scale>1 else im
    except (OSError,tk.TclError):
        return None

def mix(a,b,k):
    return '#'+''.join(f'{round(int(a[i:i+2],16)*(1-k)+int(b[i:i+2],16)*k):02x}' for i in (1,3,5))

class Emblem:
    def __init__(self,c,text):
        self.c=c
        brand=read()
        self.red=red=brand['accent']
        self.bg='#0b0b11'
        # Raster-free radial lighting and segmented compass ring.
        for i in range(40):
            r=122-i*1.75
            c.create_oval(380-r,115-r,380+r,115+r,outline='',fill=mix(self.bg,red,.20*(i/39)**2))
        for i in range(88):
            angle=math.tau*i/88
            x,y=math.cos(angle),math.sin(angle)
            r=84 if i%11==0 else 79
            c.create_line(380+76*x,115+76*y,380+r*x,115+r*y,fill=red if i%11==0 else '#623044')
        for r,color in [(72,'#582137'),(68,'#140e18'),(65,'#101018')]:
            c.create_oval(380-r,115-r,380+r,115+r,fill=color,outline='')
        self.orbit=[]
        for j in range(2):
            for i in range(6):
                self.orbit.append(c.create_line(0,0,0,0,width=2,fill=mix('#582137',red,(i+1)/6)))
        self.sides=[]
        for side in [-1,1]:
            for i in range(52):
                x=380+side*(97+i*4.9)
                color=mix(red,'#331829',i/52)
                self.sides.append((c.create_line(x,115,x,116,width=2,capstyle='round',fill=color),x,i,side))
        self.spark=[]
        for i in range(56):
            self.spark.append(c.create_oval(0,0,1,1,outline='',fill=mix(red,'#fff3fa',(i%7)/8)))
        self.logo=png(c) if hasattr(c,'tk') else None
        if self.logo is not None:
            c.create_image(380,115,image=self.logo)
        else:
            # Faceted initials, slanted forward with a play glyph inside D.
            d=[(-50,-21),(-20,-21),(-10,-18),(-4,-10),(-4,2),(-10,14),(-22,21),(-58,21),(-52,-10),(-39,-10),(-43,10),(-25,10),(-19,6),(-16,-3),(-19,-10),(-52,-10)]
            m=[(-7,21),(2,-21),(15,-21),(24,0),(41,-21),(55,-21),(46,21),(33,21),(38,-1),(20,19),(10,-1),(6,21)]
            def facet(points,color,dy=0):
                c.create_polygon(*(v for x,y in points for v in (380+x,115+y+dy)),fill=color)
            facet(d,mix(red,'#000000',.58),4)
            facet(m,'#646276',4)
            facet(d,red)
            facet(m,'#f8f8ff')
            facet([(-50,-21),(-20,-21),(-10,-18),(-4,-10),(-18,-14),(-51,-14)],mix(red,'#ffffff',.25))
            facet([(-37,-7),(-25,0),(-39,7)],red)
            facet([(20,19),(38,-1),(41,-21),(24,0)],'#c7c6d5')
        self.shine=[c.create_line(0,0,1,1,fill=color,width=width) for width,color in [(3,red),(1,'#fff0f6')]]
        text(380,215,brand['name'],min(26,round(520/len(brand['name']))),'#fff9fc',True,'center')
        text(380,241,brand['tagline'],12,mix(red,'#ffffff',.48),True,'center')
        text(32,29,'DubSync   /   0.11',12,'#a99fac',True)
        text(728,29,'Hotline   '+brand['hotline'],13,'#cfc6d2',False,'e')
    def animate(self,t,quiet):
        c=self.c
        t=1.25 if quiet else t
        for j,item in enumerate(self.orbit):
            u=(j//6)*math.pi+(j%6)*.12+t*1.65
            c.coords(item,*(v for i in range(4) for v in (380+72*math.cos(u+i*.041),115+72*math.sin(u+i*.041))))
        for item,x,i,side in self.sides:
            k=i/52
            envelope=math.sin(math.pi*k)**.7
            h=1+envelope*(6+26*math.sin(8*k-2.6*t+side*.4)**2+9*math.cos(38*k+3*t)**2)
            y=115+envelope*math.sin(10*k-t*3)*5
            c.coords(item,x,y-h,x,y+h)
        for i,item in enumerate(self.spark):
            a=math.tau*i/56
            k=(t*.39+i*.618)%1
            x=380+math.cos(a)*(79+240*(1-k)**2)
            y=115+math.sin(a)*(78+14*math.cos(i*2.31))
            r=.35+.9*math.sin(k*math.pi)**2
            c.coords(item,x-r,y-r,x+r,y+r)
        u=(t%2.8)/.70
        if quiet or u>1:
            for item in self.shine:c.coords(item,-10,-10,-9,-9)
        else:
            x=331+98*u
            for item,l in zip(self.shine,[3,6]):c.coords(item,x-l,122,x+l,108)
