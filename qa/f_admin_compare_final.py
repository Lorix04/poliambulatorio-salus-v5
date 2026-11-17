"""F48 self-contained Administration mockup comparison.

Uses ONLY references bundled with the project; retains both a 1487x1058
viewport crop and the complete (possibly taller) screenshot.  Prints and
saves explicit lengths, crop metrics, fixture caveats and per-region metrics.
"""
from PIL import Image, ImageChops, ImageEnhance, ImageStat, ImageDraw
from pathlib import Path
import json, argparse

PROJECT=Path(__file__).resolve().parents[1]
QA=PROJECT/'qa'
REFERENCE=QA/'admin_f48_evidence'
REFS={'users':'mockup_users.png','detail':'mockup_detail.png','new':'mockup_new.png'}

def mae(a,b):
    return round(sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3,3)

def viewport_crop(image, size):
    w,h=size
    output=Image.new('RGB',(w,h),'white')
    output.paste(image.crop((0,0,min(w,image.width),min(h,image.height))),(0,0))
    return output

def run(variant='after', origin='before', output=None):
    out=Path(output) if output else REFERENCE/'comparisons'
    out.mkdir(parents=True,exist_ok=True)
    results=[]
    for name,refname in REFS.items():
        ref=Image.open(REFERENCE/refname).convert('RGB')
        if ref.size!=(1487,1058):raise ValueError(f'Unexpected reference size {name} {ref.size}')
        raw_before=Image.open(REFERENCE/origin/'reference'/f'{name}.png').convert('RGB')
        raw_after=Image.open(REFERENCE/variant/'reference'/f'{name}.png').convert('RGB')
        before=viewport_crop(raw_before,ref.size)
        after=viewport_crop(raw_after,ref.size)
        d=out/name;d.mkdir(exist_ok=True,parents=True)
        diff=ImageChops.difference(ref,after)
        bright=ImageEnhance.Contrast(ImageEnhance.Brightness(diff).enhance(2.5)).enhance(1.3)
        items={'mockup.png':ref,'before_viewport.png':before,'after_viewport.png':after,
               'overlay.png':Image.blend(ref,after,.5),'difference_raw.png':diff,
               'difference_enhanced.png':bright,'after_fullpage.png':raw_after}
        for fn,img in items.items():img.save(d/fn)
        strip=Image.new('RGB',(ref.width*3,ref.height+36),'white')
        draw=ImageDraw.Draw(strip)
        for i,(title,img) in enumerate([('MOCKUP',ref),('F48 - 1487×1058',after),('DIFFERENCE (amplified)',bright)]):
            strip.paste(img,(i*ref.width,36));draw.text((i*ref.width+15,10),title,fill=(12,47,68))
        strip.save(d/'comparison.jpg',quality=87)
        row={'page':name,'reference_viewport':list(ref.size),
             'before_capture_size':list(raw_before.size),'after_capture_size':list(raw_after.size),
             'fullpage_height':raw_after.height,'below_fold_pixels':max(0,raw_after.height-ref.height),
             'mae_viewport_before':mae(ref,before),'mae_viewport_after':mae(ref,after),
             'note':'Deterministic synthetic API fixture, not real clinical/account data. Browser antialiasing and fonts may differ.'}
        results.append(row);print(row,flush=True)
    (out/'metrics.json').write_text(json.dumps(results,indent=2,ensure_ascii=False))
    return results

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--variant',default='after');a.add_argument('--origin',default='before')
    args=a.parse_args();run(args.variant,args.origin)
