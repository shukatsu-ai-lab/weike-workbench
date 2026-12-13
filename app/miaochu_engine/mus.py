import numpy as np, wave, struct
SR=44100
def note(f,d,amp=0.3,kind='sine',vib=0.0):
    t=np.linspace(0,d,int(SR*d),False)
    if kind=='sine': w=np.sin(2*np.pi*f*t)
    elif kind=='tri': w=2/np.pi*np.arcsin(np.sin(2*np.pi*f*t))
    elif kind=='sq': w=np.sign(np.sin(2*np.pi*f*t))
    else: w=np.zeros_like(t)
    if vib: w*= (1+vib*np.sin(2*np.pi*5.5*t))
    env=np.minimum(1,np.linspace(0,1,len(w)))*np.exp(-2.2*np.linspace(0,1,len(w)))
    return w*amp*env
def build(prog,bpm=92,root='C',bars=4,dur=None):
    # 五声音阶（宫调式）：避免任何版权旋律
    scale={'C':[261.63,293.66,329.63,392.00,440.00,523.25],
           'A':[220.00,261.63,293.66,329.63,392.00,440.00],
           'F':[174.61,220.00,261.63,293.66,349.23,392.00],
           'G':[196.00,246.94,293.66,329.63,392.00,440.00]}[root]
    spb=60.0/bpm; out=[]
    for b in range(bars):
        for i,n in enumerate(scale):
            f=scale[(i+b)%len(scale)]*(1 if i%2==0 else 0.5)
            out.append(note(f,spb*0.5,0.22,'tri'))
        out.append(note(scale[b%len(scale)]/2,spb*0.5,0.12,'sine'))
    y=np.concatenate(out)
    # 轻混响：多抽头延迟
    dl=[int(SR*x) for x in (0.031,0.047,0.071)]
    for g,d in zip((0.18,0.13,0.09),dl):
        y[d:]+= y[:-d]*g
    y=np.tanh(y*1.3)  # 软限幅
    peak=np.max(np.abs(y)) or 1; y=y/peak*0.85
    return y
def write(path,y):
    with wave.open(path,'w') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(b''.join(struct.pack('<h',int(max(-1,min(1,s))*32767)) for s in y))
    return path
if __name__=='__main__':
    import sys
    y=build(sys.argv[2] if len(sys.argv)>2 else 'C')
    write(sys.argv[1],y); print('ok',len(y)/SR,'s')
