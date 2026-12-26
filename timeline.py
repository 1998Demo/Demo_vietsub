"""Compact display only. Layer visibility in the renderer is independent."""
from studio_core import TRACKS
def layout(m,compact=True,selected=None):
    used={c['k'] for c in m['clips']}
    if not compact:
        return [k for k in TRACKS if k in used or k in ('S1','S2','V1','A1','A2')]
    text='S2' if 'S2' in used or 'S1' not in used else 'S1'
    audio=next((k for k in ('A1','A2','A3') if k in used),'A1')
    if selected in ('T1','S1','S2'):text=selected
    if selected in ('A1','A2','A3'):audio=selected
    return [text,'V1',audio]

def wave(t,values,a,b,y,h,factor,offset=0,speed=1,color='#b1f4ce'):
    if not values:return
    for x in range(int(a)+2,int(b)-1,2):
        i=int((offset+(x-a)/factor*speed)*.4)
        if i>=len(values):break
        v=max(values[i:i+max(1,int(.8/factor))] or [0])
        peak=min(h,max(0.5,h*(v/58)**.68))
        t.create_line(x,y-peak,x,y+peak,fill=color,width=1.6)

def chip(t,a,b,y,h,color,edge):
    r=min(4,(b-a)/2);u=y+4;v=y+h-4
    t.create_polygon(a+r,u,b-r,u,b,u,b,u+r,b,v-r,b,v,b-r,v,a+r,v,a,v,a,v-r,a,u+r,a,u,
                     fill=color,outline=edge,smooth=True,splinesteps=5)
