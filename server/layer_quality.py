"""Prepare an immutable empty-lettering plate and pixel ownership masks for a template page."""
import hashlib
import json

import numpy as np
from PIL import Image, ImageFilter

from recognition_cache import locked, publish_json
from store import DATA, Problem, dump, image_path, png


VERSION = 5


def rect(layer):
    x,y=layer["x"],layer["y"]
    return x,y,x+layer["width"],y+layer["height"]


def region(box):
    x,y,r,b=box
    return np.s_[y:b,x:r]


def overlap(a,b):
    x,y=max(a[0],b[0]),max(a[1],b[1])
    r,end=min(a[2],b[2]),min(a[3],b[3])
    return (x,y,r,end) if x<r and y<end else None


def local(box, origin):
    x,y=origin[:2]
    return region((box[0]-x,box[1]-y,box[2]-x,box[3]-y))


def palette(pixels,n=3):
    if not len(pixels):return []
    sample=pixels[::max(1,len(pixels)//12000)].astype(int)
    bins=(sample//32) @ np.array([64,8,1])
    counts=np.bincount(bins,minlength=512)
    colors=[]
    for index in np.argsort(counts)[::-1]:
        if len(colors)==n or counts[index]<max(1,counts.max()*.14):break
        color=np.median(sample[bins==index],axis=0).astype(int)
        if all(np.max(np.abs(color-other))>50 for other in colors):colors.append(color)
    return [c.tolist() for c in colors]


def distance(rgb,color):
    return np.abs(rgb.astype(np.int16)-np.asarray(color,dtype=np.int16)).max(axis=-1)


def nearest(rgb,colors):
    if not colors:return np.full(rgb.shape[:-1],512,dtype=np.int16)
    return np.minimum.reduce([distance(rgb,c) for c in colors])


def blend_distance(rgb,base,colors):
    """Colour error against an antialiased mixture of paper and each known ink."""
    base=np.asarray(base,dtype=np.float32)
    delta=rgb.astype(np.float32)-base
    error=distance(rgb,base)
    for color in colors:
        axis=np.asarray(color,dtype=np.float32)-base
        mix=(np.einsum("...c,c->...",delta,axis)/max(1,float(axis@axis))).clip(0,1)
        error=np.minimum(error,np.abs(delta-mix[...,None]*axis).max(axis=-1))
    return error


def mask_image(ref):
    with Image.open(image_path(ref)) as im:return im.convert("L")


def alpha(layer):
    with Image.open(image_path(layer["image"])) as im:
        return np.asarray(im.convert("RGBA").getchannel("A"))>0


def interpolate_paper(pixels, mask, paper):
    """Interpolate across old strokes using the direction with the most consistent neighbours."""
    if not mask.any():return pixels.copy(),False
    h,w=mask.shape
    yy,xx=np.ogrid[:h,:w]
    x0=np.maximum.accumulate(np.where(mask,-1,xx),axis=1)
    x1=np.minimum.accumulate(np.where(mask,w,xx)[:,::-1],axis=1)[:,::-1]
    y0=np.maximum.accumulate(np.where(mask,-1,yy),axis=0)
    y1=np.minimum.accumulate(np.where(mask,h,yy)[::-1,:],axis=0)[::-1,:]
    l=pixels[yy,x0.clip(0,w-1)].astype(np.int16);r=pixels[yy,x1.clip(0,w-1)].astype(np.int16)
    t=pixels[y0.clip(0,h-1),xx].astype(np.int16);b=pixels[y1.clip(0,h-1),xx].astype(np.int16)
    dx=np.where((x0>=0)&(x1<w),np.abs(l-r).max(2),512)
    dy=np.where((y0>=0)&(y1<h),np.abs(t-b).max(2),512)
    filled=np.where((dx<=dy)[:,:,None],(l+r)//2,(t+b)//2)
    filled[np.minimum(dx,dy)==512]=paper
    out=pixels.copy();out[mask]=filled[mask]
    return out,bool(np.mean(np.minimum(dx,dy)[mask]>50)>.12)


def continue_decoration(pixels, repaired, missing, paper, color, vertical):
    """Continue an antialiased flat rule through a removed stroke along its long axis."""
    if vertical:
        pixels=pixels.swapaxes(0,1);repaired=repaired.swapaxes(0,1);missing=missing.T
    paper=np.array(paper,dtype=np.float32)
    axis=np.asarray(color,dtype=np.float32)-paper
    delta=pixels.astype(np.float32)-paper
    coverage=(np.einsum("...c,c->...",delta,axis)/max(1,float(axis@axis))).clip(0,1)
    on_rule=np.abs(delta-coverage[...,None]*axis).max(axis=2)<18
    for row in np.flatnonzero(missing.any(axis=1)):
        anchors=np.flatnonzero(on_rule[row]&~missing[row])
        if len(anchors)<2:continue
        gaps=np.flatnonzero(missing[row])
        gaps=gaps[(gaps>anchors[0])&(gaps<anchors[-1])]
        if gaps.size:
            values=np.interp(gaps,anchors,coverage[row,anchors])
            repaired[row,gaps]=np.rint(paper+values[:,None]*axis).clip(0,255).astype(np.uint8)


def make_proof(spec):
    with Image.open(image_path(spec["source"])) as im:source=np.asarray(im.convert("RGB"))
    h,w=source.shape[:2]
    blank=source.copy()
    texts=[l for l in spec["layers"] if l["kind"]=="text" and l["replaceable"]]
    fixed=[l for l in spec["layers"] if l["kind"]!="background"]
    masks={}; styles={}; issues=[]; corrected=0
    def issue(key,reason):
        row={"field":key,"reason":reason}
        if row not in issues:issues.append(row)
    for l in texts:
        key=l["id"];box=rect(l);x,y,r,b=box
        pixels=source[region(box)]
        border=np.concatenate((source[max(0,y-1),x:r],source[min(h-1,b),x:r],
                               source[y:b,max(0,x-1)],source[y:b,min(w-1,r)]))
        paper=palette(border,1)[0]
        opaque=alpha(l)
        contrast=distance(pixels,paper)
        inks=palette(pixels[opaque&(contrast>64)])
        ink_distance=nearest(pixels,inks)
        erase=opaque & (contrast>14)
        locked_colors=[]
        rules=[]
        protected_here=np.zeros(erase.shape,bool)
        for other in fixed:
            if other is l:continue
            ob=rect(other);cross=overlap(box,ob)
            if not cross:continue
            here,there=local(cross,box),local(cross,ob)
            if other["kind"]=="text":
                shared=alpha(other)[there]
                if (shared & (contrast[here]>64)).any():
                    issue(key,"文字区域与 "+other["id"]+" 相交，请检查叠放顺序")
                if not other["replaceable"]:
                    protected_here[here] |= shared
                    erase[here] &= ~shared
                continue
            if other["id"] not in masks:masks[other["id"]]=alpha(other).copy()
            mask=masks[other["id"]]
            original=source[region(ob)]
            sample=mask & (distance(original,paper)>55)
            # Learn the decoration's colours from pixels outside ALL editable lettering.
            for text in texts:
                common=overlap(rect(text),ob)
                if common:sample[local(common,ob)]=False
            decor=palette(original[sample])
            locked_colors.extend(decor)
            shared=mask[there].copy()
            ink=ink_distance[here];ornament=nearest(pixels[here],decor)
            owned=shared & (ink<65) & (ink+26<ornament)
            if not decor:owned[:]=False
            elif inks and all(nearest(np.asarray(c),decor)>65 for c in inks):
                clean_error=blend_distance(pixels[here],paper,decor)
                # This also catches old ink antialiased against the decoration.
                dirty_error=np.minimum.reduce([blend_distance(pixels[here],c,inks) for c in [paper,*decor]])
                owned |= shared & (clean_error>18) & (dirty_error+8<clean_error)
            ambiguous=shared & (ink<65) & ~owned & ((np.abs(ink-ornament)<28) | (not decor))
            if ambiguous.any():issue(key,"与 "+other["id"]+" 的笔画像素难以区分，请检查空字底图")
            # Paper in an opaque decor crop must not cover new letters either.
            mask[there] &= ~owned & (contrast[here]>18)
            protected_here[here] |= mask[there]
            corrected+=int(owned.sum())
            erase[here]=(erase[here] & ~shared) | owned
            ow,oh=other["width"],other["height"]
            if len(decor)==1 and max(ow,oh)>=3*min(ow,oh) and owned.any():
                rules.append((here,decor[0],oh>ow))
        # Detect original letters that reach past a proposed text box.
        for a,neighbour in ((pixels[0],source[max(0,y-1),x:r]),(pixels[-1],source[min(h-1,b),x:r]),
                            (pixels[:,0],source[y:b,max(0,x-1)]),(pixels[:,-1],source[y:b,min(w-1,r)])):
            if inks and ((nearest(a,inks)<35)&(nearest(neighbour,inks)<35)&(nearest(a,locked_colors)>55)).sum()>=2:
                issue(key,"原字笔画延伸到图层边缘，请确认拆层范围")
                break
        # Include light antialias edges of the old ink, but preserve neighbouring artwork.
        halo=np.asarray(Image.fromarray(erase.astype('uint8')*255).filter(ImageFilter.MaxFilter(7)))>0
        erase |= halo & ~protected_here
        # Include a small ring of actual paper so strokes at the box edge can be filled.
        outer=(max(0,x-3),max(0,y-3),min(w,r+3),min(h,b+3))
        sample=source[region(outer)]
        patch_mask=np.zeros(sample.shape[:2],bool);inner=local(box,outer);patch_mask[inner]=erase
        cleaned,uncertain=interpolate_paper(sample,patch_mask,paper)
        for here,color,vertical in rules:
            continue_decoration(pixels[here],cleaned[inner][here],erase[here],paper,color,vertical)
        blank[region(box)][erase]=cleaned[inner][erase]
        if uncertain:issue(key,"文字覆盖的底纹难以连续还原，请复核空字底图")
        if inks and erase.any() and (nearest(cleaned[inner][erase],inks)<28).mean()>.025:
            issue(key,"空字底图仍有与原字接近的笔画颜色")
        if not inks:issue(key,"无法可靠分离文字颜色和底色")
        styles[key]=dict(erase=png(Image.fromarray(erase.astype('uint8')*255)),paper=paper,inks=inks,
                         decor=locked_colors,display=l["height"]>=48 and l.get("maxLines",1)==1)
    protected={key:png(Image.fromarray(mask.astype('uint8')*255)) for key,mask in masks.items()}
    return dict(version=VERSION,blank=png(Image.fromarray(blank)),styles=styles,protected=protected,
                issues=issues,correctedPixels=corrected)


def page_proof(spec):
    # Immutable asset hashes, geometry and edit permissions identify the actual render specification.
    geometry=[(l["id"],l["image"],*rect(l),l["kind"],l["replaceable"],l.get("maxLines",1)) for l in spec["layers"]]
    digest=hashlib.sha256(dump([VERSION,spec["source"],geometry]).encode()).hexdigest()
    directory=DATA/"analysis"/"layer-quality"
    directory.mkdir(parents=True,exist_ok=True)
    path=directory/(digest+".json")
    with locked(path):
        if path.exists():
            try:
                proof=json.loads(path.read_bytes())
                for ref in [proof["blank"],*proof["protected"].values(),*(s["erase"] for s in proof["styles"].values())]:
                    image_path(ref)
                return proof
            except (KeyError, ValueError, OSError, Problem):
                pass
        proof=make_proof(spec)
        publish_json(path,proof)
        return proof
