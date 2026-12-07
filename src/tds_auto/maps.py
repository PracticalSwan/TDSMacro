"""Read-only identification of the four physical vote-board headers."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from PIL import Image
import cv2
import numpy as np
import re
from .resources import LocalOCR
from .observer import ink,overlap

@dataclass(frozen=True)
class Board:
    index: int
    box: tuple[int,int,int,int]
    title: str


def voting_floor(frame,require_both=True,for_strafe=False,map_name='Dead Ahead',*,holiday=False,vip=False,vip_return=False):
    """Flat voting walkway beside both feet in the verified third-person view."""
    if frame.size!=(1920,991):
        return False
    supported=0
    margins=[]
    # Wretched Front uses the same neutral stone, rendered darker in the
    # current map-vote lighting. Keep the Dead Ahead threshold unchanged.
    minimum=45 if map_name=='Wretched Front' else 80
    chroma_limit=60 if map_name=='Wretched Front' else 30
    support_fraction=.55 if map_name=='Wretched Front' and not require_both else .70
    # A sideways step needs ten more pixels of stone toward the feet. The
    # original support regions still govern edge correction and lost-floor stop.
    bottom=735 if for_strafe else 725
    for index,box in enumerate(((835,680,875,bottom),(1045,680,1085,bottom))):
        extended=holiday and vip and for_strafe and index==1
        pixels=np.asarray(frame.crop((1020,680,1120,bottom) if extended else box).convert('RGB')).astype(np.int16)
        if holiday:
            # The outside landing is blue-lit snow. Keep both independent
            # margins mandatory; the wooden entry platform is a different phase.
            red,green,blue=(pixels[:,:,i] for i in range(3))
            neutral=(pixels.max(axis=2)-pixels.min(axis=2)<30)&(pixels.min(axis=2)>80)
            snow=((red>90)&(green>=red)&(green-red<65)&(blue>=green)
                  &(blue-green<70)&(blue-red<130)&(blue>145))
            # The flat lane in front of the boards is deeper blue ice, distinct
            # from the snow landing and dark blue machinery beside it.
            ice=((red>=90)&(red<180)&(green>=140)&(green<205)&(blue>=210)
                 &(green-red>=35)&(green-red<=75)&(blue-green>=55)
                 &(blue-green<=100)&(blue-red>=90)&(blue-red<=165))
            surface=neutral|snow|ice
            supported+=int((surface[:,25:65] if extended else surface).mean()>=.70)
            if vip:
                margins.append((pixels,surface))
            continue
        stone=(pixels.max(axis=2)-pixels.min(axis=2)<chroma_limit)&(pixels.min(axis=2)>minimum)
        supported+=int(stone.mean()>=support_fraction)
    if holiday:
        return supported==2 or (vip and for_strafe and _holiday_vip_border(frame,margins,vip_return=vip_return))
    return supported==2 if require_both else supported>=1


def _holiday_vip_border(frame,margins,*,vip_return=False):
    """The thin machine-pad border, bound to two independently striped floor patches."""
    if len(margins)!=2:
        return False
    # The curved rim enters the right contact on approach and the left contact
    # on return. The other contact must remain ordinary verified floor.
    left_border=margins[0][1].mean()<.70
    other=margins[1][1][:,25:65] if left_border else margins[0][1]
    if other.mean()<.70:
        return False
    pixels,snow=margins[0 if left_border else 1]
    red,green,blue=(pixels[:,:,i] for i in range(3))
    core=(red>180)&(green<100)&(blue<110)&(red>2*green)&(red>2*blue)
    border=core
    return_bevel=False
    if not left_border:
        # The holiday pad's right rim has a narrow highlighted bevel. Count
        # it only next to a saturated rim on the same row; all shape and
        # independent striped-pad checks below still apply.
        bevel=(red>=245)&(green>=100)&(green<=150)&(blue>=green)&(blue-green<=10)&(red-blue>=95)
        nearby=cv2.dilate(border.astype(np.uint8),np.ones((1,17),np.uint8)).astype(bool)
        border=core|(bevel&nearby)
        if vip_return and (snow|border)[:,25:].mean()<.95:
            # The return angle exposes a wider pink highlight on the same
            # saturated rim. Only this input path and its two pad anchors
            # can use the measured highlight; the approach is unchanged.
            pale=(red>=250)&(green>=151)&(green<=179)&(blue>=green)&(blue-green<=8)&(red-blue>=70)
            adjacent=cv2.dilate(core.astype(np.uint8),np.ones((1,41),np.uint8)).astype(bool)
            border=core|((bevel|pale)&adjacent)
            return_bevel=True
    # The right context starts 25 pixels inside the physical foot margin and
    # can contain the avatar's hand. The left crop is already the exact contact.
    support=(snow|border) if left_border else (snow|border)[:,25:]
    contact=(snow|border) if left_border else (snow|border)[:,25:65]
    width=40 if left_border else 100
    # Native return contact: 38.9% snow, 61.1% saturated curved rim.
    # Keep this measured envelope local to the left rim and retain both pad anchors.
    # The measured narrow left return rim covers 64.3% of the contact.
    # Keep this exception return-only, with nearly complete support, and
    # require its exact shape and original stripe witnesses below.
    left_return_narrow=(left_border and vip_return and .34<=snow.mean()<=.36
                        and .63<=border.mean()<=.65 and support.mean()>=.98)
    ordinary=(snow.mean()>=(.38 if left_border else .40)
              and .10<=border.mean()<=(.62 if left_border else .60))
    if pixels.shape[1]!=width or not ((ordinary or left_return_narrow)
            and support.mean()>=.95 and contact.mean()>=.95):
        return False
    widths=border.sum(axis=1)
    rows=widths>5
    centers=(border*np.arange(width)).sum(axis=1)/np.maximum(widths,1)
    # Apply the measured width/continuous-row limit to the saturated
    # stripe itself. The measured adjacent bevel may add at most 8 px.
    core_widths=core.sum(axis=1)
    core_width=np.percentile(core_widths,95)
    core_rows=(core_widths>5).mean()
    span=np.ptp(centers[rows]) if rows.any() else 0
    # The far approach can clip the left rim to roughly 21px in 43 rows.
    # Require the native range, full existing coverage, and both pad anchors.
    clipped_approach=(left_border and not vip_return and .66<=snow.mean()<.70
                      and .30<=border.mean()<=.34 and 21<=core_width<=22
                      and .77<=core_rows<=.80 and 7<=span<=9)
    if not clipped_approach and (core_rows<.90 or core_width>(36 if left_border else 55)
            or np.percentile(widths,95)>(36 if left_border else 58) or span<2):
        return False
    # The observed pad has light stripes which vary predominantly in red.
    # A red prop/train or plain snow alone cannot establish this surface.
    def striped(box):
        sample=np.asarray(frame.crop(box).convert('RGB')).astype(np.int16)
        if (sample.min(axis=2)>140).mean()<.95:
            return False
        contrast=np.percentile(sample,95,axis=(0,1))-np.percentile(sample,5,axis=(0,1))
        return contrast[0]>=14 and contrast[1]<=10 and contrast[2]<=10
    if left_return_narrow:
        return (28<=core_width<=30 and core_rows==1 and 3<=span<=5
                and all(striped(box) for box in ((1340,835,1400,875),(1460,835,1520,875))))
    if return_bevel or clipped_approach:
        return all(striped(box) for box in ((1370,765,1430,805),(1510,785,1570,825)))
    higher_pair=((1280,640,1340,680),(1520,680,1580,720))
    if not left_border and core_width>51:
        # The early curved approach has a measured 55px core, with both
        # stripe anchors higher on the pad. Do not widen the ordinary path.
        return all(striped(box) for box in higher_pair)
    if striped((1340,835,1400,875)):
        if striped((1460,835,1520,875)):
            return True
        # At the right approach rim the present stack casts over the
        # second patch; its lower neighbor still shows the same pad stripes.
        if not left_border and striped((1460,875,1520,915)):
            return True
    # The measured right-side approach perspective shifts the pad stripes
    # above the original pair. Accept the alternate pair together, never
    # mix patches from the two poses or relax their color thresholds.
    if left_border:
        return False
    if all(striped(box) for box in ((1370,765,1430,805),(1510,785,1570,825))):
        return True
    # The measured narrow rim retains both higher anchors even when the
    # lower stripe pair is obscured. Return exposes less of the same rim.
    rim_fraction=border.mean()
    return (48<=core_width<=50
            and (.34<=rim_fraction<=.37 if vip_return else .40<=rim_fraction<=.45)
            and all(striped(box) for box in higher_pair))


def title_matches(text,name='Dead Ahead'):
    """Read the complete map phrase within harmless surrounding OCR noise."""
    phrase=re.escape(name.casefold()).replace(r'\ ',r'\s*')
    return bool(re.search(r'(?<![a-z])'+phrase+r'(?:[il])?(?![a-z])',text.casefold()))


def spawn_board_row(frame,*,holiday=False,diagnostics=None):
    """Locate the distant four-banner row before walking; no map identity implied."""
    if frame.size!=(1920,991):
        return None
    if holiday:
        panels=_holiday_header_boxes(frame,camera=True)
        boxes=[((x1+x2)/2,(y1+y2)/2,x2-x1) for x1,y1,x2,y2 in panels]
        partial=(len(boxes)==3 and all(55<=b[2]<=180 for b in boxes)
                 and all(60<=right[0]-left[0]<=200 for left,right in zip(boxes,boxes[1:])))
        if diagnostics is not None:
            diagnostics['partial_row']=partial
            diagnostics['panels']=panels
        if (len(boxes)!=4 or any(not 55<=b[2]<=180 for b in boxes)
                or any(not 60<=right[0]-left[0]<=200 for left,right in zip(boxes,boxes[1:]))
                or max(b[2] for b in boxes)>1.7*min(b[2] for b in boxes)):
            return None
        return tuple(sum(b[i] for b in boxes)/4 for i in (0,1))
    pixels=np.asarray(frame.crop((0,240,1920,320)).convert('RGB')).astype(np.float32)
    red,green,blue=(pixels[:,:,i] for i in range(3))
    mask=np.uint8((red>170)&(red>green*1.4)&(red>blue*1.4))*255
    # Trim red thumbnail decorations beneath the upper four map-board ribbons.
    # Retain the existing four-header, alignment, and separation checks.
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    boxes=[]
    for contour in contours:
        x,y,w,h=cv2.boundingRect(contour)
        if 55<=w<=180 and 10<=h<=40 and 3<=w/h<=8 and cv2.contourArea(contour)>600:
            boxes.append((x+w/2,y+240+h/2,w))
    if len(boxes)!=4:
        return None
    boxes.sort()
    if max(b[1] for b in boxes)-min(b[1] for b in boxes)>12:
        return None
    if any(not 60<=right[0]-left[0]<=200 for left,right in zip(boxes,boxes[1:])):
        return None
    if max(b[2] for b in boxes)>1.7*min(b[2] for b in boxes):
        return None
    return tuple(sum(b[i] for b in boxes)/4 for i in (0,1))


def _holiday_caption_mask(frame,box):
    pixels=np.asarray(frame.crop(box).convert('RGB')).astype(np.float32)
    red,green,blue=(pixels[:,:,i] for i in range(3))
    return (red>110)&(green>red*.25)&(red>green*1.3)&(red>blue*1.6)&(blue>red*.15)


def _holiday_header_boxes(frame,*,camera=False,vip_return=False,rail_lower=False,after_vote=False):
    """Measured brown caption panels; red garlands and vertical poles are excluded."""
    mask=np.uint8(_holiday_caption_mask(frame,(0,240,1920,315)))*255
    if rail_lower:
        mask[:50]=0
    elif camera:
        # At spawn a wooden post can join a caption's warm pixels above the
        # panel. The lower caption band still exposes all four physical panels.
        # Full-height title/entry reads retain their original region.
        mask[:45]=0
    # Join gaps in the letter row horizontally, without joining the title to
    # differently coloured thumbnail art below it.
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((1,11),np.uint8))
    mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((1,25),np.uint8))
    # The outlined lettering splits a single panel into overlapping upper and
    # lower strips. Join only the measured vertical gap inside this title band.
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,1),np.uint8))
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    boxes=[]
    for contour in contours:
        x,y,w,h=cv2.boundingRect(contour)
        clipped=x+w==frame.width
        left_vip_panel=(vip_return and not camera and x==0 and
                        ((210<=w<=285 and 37<=h<=55) or
                         (175<=w<210 and 42<=h<=50 and 27<=y<=35 and y+h>=73)))
        if (x>0 or left_vip_panel) and x+w<=frame.width and 60<=w<=450 and 10<=h<=75 and (1 if clipped else 2.5)<=w/h<=18:
            boxes.append((x,y+240,x+w,y+240+h))
    # Disconnected parts of one panel can have overlapping bounds even after
    # the letter-gap join. Merge only that overlap, never adjacent boards.
    merged=[]
    for box in sorted(boxes):
        matches=[]
        for index,other in enumerate(merged):
            horizontal=min(box[2],other[2])-max(box[0],other[0])
            vertical=min(box[3],other[3])-max(box[1],other[1])
            height=max(box[3],other[3])-min(box[1],other[1])
            clipped=max(box[2],other[2])==frame.width
            if (horizontal>=.8*min(box[2]-box[0],other[2]-other[0])
                    and (vertical>0 or (clipped and -15<=vertical<=0)) and height<=75):
                matches.append(index)
        parts=[box]+[merged[index] for index in matches]
        merged=[other for index,other in enumerate(merged) if index not in matches]
        merged.append((min(b[0] for b in parts),min(b[1] for b in parts),max(b[2] for b in parts),max(b[3] for b in parts)))
    boxes=merged
    boxes.sort()
    if vip_return and boxes and boxes[0][0]==0:
        # At the named machine, the near-left caption can run off-screen.
        # Require its real broad contour and three aligned, measured neighbors.
        neighbors=boxes[1:]
        centers=[(b[0]+b[2])/2 for b in neighbors]
        if (len(neighbors)!=3 or not 75<=neighbors[0][0]-boxes[0][2]<=120
                # The far visible caption can meet the band bottom at 47px
                # in the confirmed machine pose; both nearer bounds stay fixed.
                or not all(140<=b[2]-b[0]<=210 and 25<=b[3]-b[1]<=(47 if i==2 and b[3]==315 else 45)
                           for i,b in enumerate(neighbors))
                or not all(205<=b-a<=265 for a,b in zip(centers,centers[1:]))
                or neighbors[-1][2]>1100):
            boxes=neighbors
    # At the near board, the far right panel may leave only a narrow
    # decorative strip. Discard that strip only with three large aligned
    # real captions; this can never authorize initial four-board binding.
    if not camera and len(boxes)==4:
        a,b,c,edge=boxes
        centers=[(v[0]+v[2])/2 for v in (a,b,c)]
        vertical=[(v[1]+v[3])/2 for v in (a,b,c)]
        # A recorded post-vote retreat leaves a 60x23px edge fragment;
        # keep the original threshold in all pre-vote and navigation reads.
        edge_height=23 if after_vote else 18
        if (edge[2]==1920 and edge[2]-edge[0]<=75 and edge[3]-edge[1]<=edge_height
                and all(v[2]-v[0]>=200 and v[3]-v[1]>=40 for v in (a,b,c))
                and max(vertical)-min(vertical)<=12
                and all(270<=y-x<=400 for x,y in zip(centers,centers[1:]))
                and edge[0]>c[2]):
            boxes=boxes[:3]
    if not 1<=len(boxes)<=4 or max((b[1]+b[3])/2 for b in boxes)-min((b[1]+b[3])/2 for b in boxes)>12:
        return ()
    return tuple(boxes)


def holiday_platform(frame):
    """Both wooden margins at the measured rail-entry staging pose."""
    if frame.size!=(1920,991):
        return False
    for box in ((835,680,875,735),(1045,680,1085,735)):
        pixels=np.asarray(frame.crop(box).convert('RGB')).astype(np.int16)
        red,green,blue=(pixels[:,:,i] for i in range(3))
        wood=(red>80)&(green>30)&(blue>15)&(red>green*1.4)&(red>blue*1.4)
        if wood.mean()<.70:
            return False
    return True


def holiday_rail_depth(frame,*,staging=False):
    """Physical platform edge consensus: True=staged, False=short, None=unknown."""
    if not holiday_platform(frame):
        return None
    def first_edge(x):
        pixels=np.asarray(frame.crop((x-12,450,x+12,653)).convert('RGB')).astype(np.int16)
        r,g,b=pixels.transpose(2,0,1)
        wood=((r>g+29)&(g>b+7)&(r>=105)&(g>=29)).mean(1)
        hits=np.flatnonzero(np.convolve(wood,np.ones(20)/20,'valid')>=.80)
        return int(hits[0]+450) if len(hits) else None
    raw=[first_edge(x) for x in (1056,1080,1125)]
    edges=[row for row in raw if row is not None and row>450]
    pairs=[(a,b) for i,a in enumerate(edges) for b in edges[i+1:] if abs(a-b)<=24]
    if any(min(a,b)>=513 for a,b in pairs):
        return True
    if any(max(a,b)<513 for a,b in pairs):
        return False
    if (staging and raw[1]==450 and raw[0] is not None
            and raw[2] is not None and raw[2]>=513
            and (raw[0]==450 or abs(raw[0]-raw[2])<=24)):
        # A central post can cover a depth strip up to the crop's top while
        # its neighbor is either clipped or shows a nearby, shallower edge.
        # Require both right-hand strips for stationary staging only; the
        # original crossing-depth consensus remains mandatory.
        alternate=first_edge(1101)
        if alternate is not None and alternate>=513 and abs(alternate-raw[2])<=24:
            return True
    return None


def _holiday_rail_row(frame,*,right_drift=False):
    if not holiday_platform(frame):
        return ()
    boxes=_holiday_header_boxes(frame)
    if len(boxes) not in (3,4):
        return ()
    # The 125px native pose left the avatar on the track. 128.5px is
    # the closest saved entry with bilateral landing evidence.
    def spacing(row):
        centers=[(b[0]+b[2])/2 for b in row]
        center=sum(centers)/4
        gaps=sorted(b-a for a,b in zip(centers,centers[1:]))
        centered=(1025<center<=1036) if right_drift else (1000<=center<=1025)
        return centered and 128.5<=gaps[1]<=150 and gaps[0]>=100 and gaps[-1]<=180
    def height(box):
        return 297<=(box[1]+box[3])/2<=307 and 308<=box[3]<=315
    def same_span(a,b):
        return abs(a[0]-b[0])<=3 and abs(a[2]-b[2])<=3 and a[3]==b[3]
    if len(boxes)==3:
        # Keep three original spans and require four actual lower contours.
        def restored_index(lower):
            if len(lower)!=4 or not spacing(lower) or not all(height(b) for b in (*boxes,*lower)):
                return None
            return next((i for i in (1,2) if all(same_span(a,b) for a,b in zip(boxes,lower[:i]+lower[i+1:]))),None)
        lower=_holiday_header_boxes(frame,camera=True)
        if not right_drift and restored_index(lower) is not None:
            return lower
        lower=_holiday_header_boxes(frame,rail_lower=True)
        restored=restored_index(lower)
        if restored is None:
            return ()
        x1,_,x2,_=lower[restored]
        # Real caption ink adds width below the narrow post. A wider column
        # with no exposed title must not count.
        upper=_holiday_caption_mask(frame,(x1,255,x2,285))
        bottom=_holiday_caption_mask(frame,(x1,300,x2,315))
        above=float(np.median(upper.sum(axis=1)))
        below=float(np.median(bottom.sum(axis=1)))
        return lower if 25<=above<=40 and below>=max(above+8,above*1.20) else ()
    if not spacing(boxes):
        return ()
    bad=[box for box in boxes if not height(box)]
    if not bad:
        return boxes
    # One measured pole joined a title above the caption. Match four
    # original spans to the existing lower band.
    if right_drift or len(bad)!=1 or not 275<=bad[0][1]<285:
        return ()
    lower=_holiday_header_boxes(frame,camera=True)
    return lower if (len(lower)==4 and spacing(lower) and all(height(b) for b in lower)
                     and all(same_span(a,b) for a,b in zip(boxes,lower))) else ()


def holiday_rail_entry(frame):
    """Four static panels certify the measured staging pose, even behind a train."""
    return bool(_holiday_rail_row(frame))


def holiday_rail_recenter(frame):
    """Permit one small camera-only adjustment for the measured right drift."""
    if holiday_rail_depth(frame) is not True:
        return None
    boxes=_holiday_rail_row(frame,right_drift=True)
    if not boxes:
        return None
    center=sum((x1+x2)/2 for x1,_,x2,_ in boxes)/4
    return round(center-1022)


def holiday_crossing(frame):
    """The verified entry pose and two independent clear snow landing regions."""
    if not holiday_rail_entry(frame):
        return False
    return holiday_landing_clear(frame)


def _holiday_cart_pair_blocks_path(frame):
    """Veto the measured green/cyan carriage pair across the jump corridor."""
    pixels=np.asarray(frame.crop((830,440,1120,590)).convert('RGB'))
    hue,saturation,value=cv2.split(cv2.cvtColor(pixels,cv2.COLOR_RGB2HSV))
    vivid=(saturation>=110)&(value>=140)
    def carts(hue_mask,min_width):
        mask=np.uint8(hue_mask&vivid)*255
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        spans=[]
        for contour in contours:
            x,y,w,h=cv2.boundingRect(contour)
            if w>=min_width and 50<=h<=95 and cv2.contourArea(contour)>=2500:
                spans.append((x,y,w,h))
        return spans
    green=carts((hue>=34)&(hue<=76),90)
    cyan=carts((hue>=80)&(hue<=101),100)
    return any(15<=rx-lx-lw<=75 and abs(ly+lh-ry-rh)<=15
               for lx,ly,lw,lh in green for rx,ry,_,rh in cyan)


def holiday_landing_clear(frame):
    """Both previously measured forward landing regions, without a pose reread."""
    if frame.size!=(1920,991):
        return False
    def snow_clear(box,minimum=.70):
        pixels=np.asarray(frame.crop(box).convert('RGB')).astype(np.int16)
        red,green,blue=(pixels[:,:,i] for i in range(3))
        neutral=(pixels.max(axis=2)-pixels.min(axis=2)<30)&(pixels.min(axis=2)>80)
        snow=((red>90)&(green>=red)&(green-red<65)&(blue>=green)
              &(blue-green<70)&(blue-red<130)&(blue>145))
        return bool((neutral|snow).mean()>=minimum)

    def wood_shaft(left,right):
        shaft=np.ones(right-left,dtype=bool)
        for top,bottom in ((382,411),(440,469),(505,530)):
            pixels=np.asarray(frame.crop((left,top,right,bottom)).convert('RGB')).astype(np.int16)
            red,green,blue=(pixels[:,:,i] for i in range(3))
            wood=(red>=105)&(green>=28)&(red-green>=33)&(green-blue>=9)&(red-blue>=52)
            shaft &= wood.all(axis=0)
        return shaft

    if not snow_clear((835,435,875,490)):
        # At this measured left post, require snow on both sides and
        # two unchanged right-side witnesses. Wider left poses cannot qualify.
        if not (snow_clear((782,435,828,490)) and snow_clear((908,435,928,490),.80)
                and snow_clear((1020,435,1055,490)) and snow_clear((1090,435,1130,490))):
            return False
        cols=np.flatnonzero(wood_shaft(832,912))+832
        return (66<=len(cols)<=70 and 836<=cols[0]<=840 and 903<=cols[-1]<=907
                and cols[-1]-cols[0]+1==len(cols) and not _holiday_cart_pair_blocks_path(frame))
    # Ordinary left witness and the cart veto still gate all right branches.
    if _holiday_cart_pair_blocks_path(frame):
        return False
    if snow_clear((1090,435,1130,490)):
        return True
    # At one measured pose the same fixed wooden pole fills the right patch.
    # Identify its tall continuous shaft well above, through and below that
    # patch. Then require clear snow on BOTH sides of it, in addition to left.
    # The caller still requires the exact rail pose and blocked -> two clear.
    # Native post locations shift inside this bounded region; require the
    # SAME contiguous 26px wooden shaft across all three height bands.
    # Neither a missing anchor nor wood at an unrelated x can qualify.
    if not snow_clear((1020,435,1055,490)):
        return False
    shaft=wood_shaft(1054,1160)
    right_shaft=shaft[31:]
    if (np.any(np.convolve(right_shaft[:55].astype(np.int16),np.ones(26,dtype=np.int16),mode='valid')==26)
            and snow_clear((1135,435,1175,490))):
        return True
    # Native x=1109..1149 shaft covers the ordinary right witness.
    # Require its full continuous width and additional snow immediately
    # either side; the left witness and cart veto above still apply.
    cols=np.flatnonzero(right_shaft)
    if (37<=len(cols)<=44 and 21<=cols[0]<=27 and 62<=cols[-1]<=67
            and cols[-1]-cols[0]+1==len(cols)
            and snow_clear((1065,435,1105,490)) and snow_clear((1160,435,1200,490))):
        return True
    # Both measured middle-post views clip the ordinary right witness.
    # Require a complete continuous shaft and the same snow on either side.
    cols=np.flatnonzero(shaft[:53])+1054
    if not 41<=len(cols)<=48 or cols[-1]-cols[0]+1!=len(cols):
        return False
    measured=(44<=len(cols)<=48 and 1055<=cols[0]<=1059 and 1100<=cols[-1]<=1104
              or 41<=len(cols)<=43 and 1054<=cols[0]<=1056 and 1095<=cols[-1]<=1097)
    return (measured and snow_clear((1108,435,1148,490))
            and snow_clear((1135,435,1175,490)))


def read_headers(frame,after_vote=False,*,holiday=False,near_left_vote=False):
    """Visible headers for tracking while walking; indices are view-relative."""
    if frame.size!=(1920,991):
        return ()
    # Backing away after the vote lowers the ribbon. Keep normal navigation's
    # narrow band; only the post-vote title check needs the taller region.
    bottom=390 if after_vote else 315
    if holiday:
        boxes=_holiday_header_boxes(frame,after_vote=after_vote)
    else:
        pixels=np.asarray(frame.crop((0,180,1920,bottom)).convert('RGB')).astype(np.float32)
        red,green,blue=(pixels[:,:,i] for i in range(3))
        mask=np.uint8((red>170)&(red>green*1.4)&(red>blue*1.4))*255
        # Same header band; restore client y coordinates after contour detection.
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        boxes=[]
        for contour in contours:
            x,y,w,h=cv2.boundingRect(contour)
            # The Wretched Front voting room uses narrower board ribbons at the
            # closer 1920x991 view; retain them so four-board indices stay physical.
            if w>100 and h>20 and cv2.contourArea(contour)>1000:
                boxes.append((x,y+180,x+w,y+180+int(h*.66)))
    if after_vote and len(boxes)>4:
        # The taller band can include red thumbnail artwork. Fall back only
        # to a complete, aligned row in the original header band.
        row=read_boards(frame)
        if row and max(board.box[1] for board in row)-min(board.box[1] for board in row)<=12:
            return row
    if not 1<=len(boxes)<=4:
        return ()
    ocr=LocalOCR()
    def read_title(box):
        x1,y1,x2,y2=box
        sample=frame.crop(box)
        if holiday:
            # White outlines defeat raw OCR on the new brown panels. Reuse
            # the existing dark-glyph threshold, once per title, without aliases.
            peak=np.asarray(sample.convert('RGB')).max(axis=2)
            mask=np.uint8(peak<100)*255
            if holiday_dead_ahead_title(mask,peak=peak):
                return 'Dead Ahead'
            text=ocr.read(Image.fromarray(mask))
            # At the measured close board-1 Vote pose, the hard mask
            # merges two letters. Try native grayscale only at that pose.
            if (near_left_vote and len(boxes)==4 and box==min(boxes)
                    and 871<=(x1+x2)/2<=875 and 252<=sample.width<=260
                    and y1==240 and 304<=y2<=308 and not title_matches(text)):
                literal=ocr.read(sample.convert('L'))
                if literal.strip().casefold()=='dead ahead':
                    return 'Dead Ahead'
            return text
        text=ocr.read(sample)
        if not (title_matches(text) or title_matches(text,'Wretched Front')):
            inset=round(sample.width*.09)
            sample=sample.crop((inset,0,sample.width-inset,round(sample.height*.90)))
            candidate=ocr.read(sample)
            if title_matches(candidate) or title_matches(candidate,'Wretched Front'):
                return candidate
            # The stylized two-word title can lose Ahead in a whole-line OCR
            # read. Dark glyph groups locate words; read each original crop.
            pixels=np.asarray(sample.convert('RGB'))
            dark=np.uint8(pixels.max(axis=2)<100)*255
            joined=cv2.morphologyEx(dark,cv2.MORPH_CLOSE,np.ones((1,3),np.uint8))
            contours,_=cv2.findContours(joined,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
            words=sorted(cv2.boundingRect(c) for c in contours if cv2.boundingRect(c)[2]*cv2.boundingRect(c)[3]>50)
            if len(words)==2:
                candidate=' '.join(ocr.read(sample.crop((max(0,x-2),max(0,y-2),min(sample.width,x+w+2),min(sample.height,y+h+2)))) for x,y,w,h in words)
                if title_matches(candidate) or title_matches(candidate,'Wretched Front'):
                    return candidate
            # A brief vote-countdown overlap can split the stylized title.
            # Binarize and enlarge only this bounded header crop as a last read.
            enlarged=sample.convert('L').point(lambda value:255 if value>80 else 0)
            enlarged=enlarged.resize((sample.width*2,sample.height*2),Image.Resampling.NEAREST)
            candidate=ocr.read(enlarged)
            if title_matches(candidate) or title_matches(candidate,'Wretched Front'):
                return candidate
            # The narrow Wretched Front ribbon needs a tighter, lower-threshold
            # crop to keep the final word from merging into its pink backdrop.
            left=x1+round((x2-x1)*.14)
            top=y1+round((y2-y1)*.18)
            right=x2-round((x2-x1)*.105)
            tight=frame.crop((left,top,right,y2)).convert('L')
            candidate=ocr.read(tight.point(lambda value:255 if value>70 else 0))
            if title_matches(candidate) or title_matches(candidate,'Wretched Front'):
                return candidate
        return text
    return tuple(Board(index,box,read_title(box))
                 for index,box in enumerate(sorted(boxes),1))


def _holiday_title_glyphs(mask):
    """The two full word silhouettes, excluding decorations touching the crop."""
    joined=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((1,3),np.uint8))
    contours,_=cv2.findContours(joined,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    words=[]
    for contour in contours:
        x,y,w,h=cv2.boundingRect(contour)
        if cv2.contourArea(contour)>20 and y>0 and y+h<mask.shape[0] and 5<=h<=25 and 1.5<=w/h<=12:
            words.append((x,y,w,h))
    words.sort()
    if len(words)!=2:
        return None
    left,right=words
    if not (.70<=left[2]/right[2]<=.90 and 1<=right[0]-left[0]-left[2]<=max(left[3],right[3])
            and abs(left[1]-right[1])<=3 and max(left[3],right[3])<=1.35*min(left[3],right[3])):
        return None
    x=min(word[0] for word in words);y=min(word[1] for word in words)
    x2=max(word[0]+word[2] for word in words);y2=max(word[1]+word[3] for word in words)
    if abs((x+x2)/2-mask.shape[1]/2)>mask.shape[1]*.12:
        return None
    resized=cv2.resize(mask[y:y2,x:x2],(128,24),interpolation=cv2.INTER_AREA)
    # Normalize one-pixel antialiasing differences after perspective resize;
    # both complete words and the unchanged correlation threshold still apply.
    return cv2.GaussianBlur(resized,(3,3),0)


@lru_cache(maxsize=1)
def _holiday_dead_ahead_reference():
    with Image.open(Path(__file__).resolve().parents[2]/'assets/ui_2191/holiday_dead_ahead_title.png') as source:
        return cv2.GaussianBlur(np.asarray(source.convert('L')),(3,3),0)


def holiday_dead_ahead_title(mask,*,peak=None):
    """Full native title pixels through the holiday bow; no OCR substitutions."""
    glyphs=_holiday_title_glyphs(mask)
    if glyphs is None:
        return False
    reference=_holiday_dead_ahead_reference()
    if float(cv2.matchTemplate(glyphs,reference,cv2.TM_CCOEFF_NORMED)[0,0])>=.75:
        return True
    if peak is None:
        return False
    # A close native Vote view softened some dark outline pixels. Retry
    # only when the original mask already gave two complete word shapes.
    alternate=_holiday_title_glyphs(np.uint8(peak<105)*255)
    return (alternate is not None and
            float(cv2.matchTemplate(alternate,reference,cv2.TM_CCOEFF_NORMED)[0,0])>=.75)


def read_boards(frame,*,holiday=False):
    """Only a complete view establishes physical board positions 1..4."""
    boards=read_headers(frame,holiday=True) if holiday else read_headers(frame)
    if len(boards)!=4:
        return ()
    widths=[board.box[2]-board.box[0] for board in boards]
    # At the too-close view, the clipped outer ribbon is much narrower than
    # the others. Keep the farther, balanced distance view accepted.
    if boards[-1].box[2]>=frame.width and max(widths)>1.7*min(widths):
        return ()
    return boards


def visible_target(frame,name='Dead Ahead',after_vote=False,diagnostics=None,*,holiday=False,near_left_vote=False):
    # Wretched Front ribbons sit lower when the camera is close to the board.
    options={'holiday':True} if holiday else {}
    if holiday and near_left_vote and name=='Dead Ahead' and not after_vote:
        options['near_left_vote']=True
    boards=read_headers(frame,after_vote=after_vote or (name=='Wretched Front' and not holiday),**options)
    if diagnostics is not None:
        # Persist only expected map-name tokens, never arbitrary OCR text.
        tokens={token for board in boards for token in re.findall(r'[a-z]+',board.title.casefold())
                if token in {'dead','ahead'}}
        diagnostics.update(header_count=len(boards),title_tokens=[token for token in ('dead','ahead') if token in tokens])
    targets=[b for b in boards if title_matches(b.title,name)]
    return targets[0] if len(targets)==1 else None


def find_target(boards,name='Dead Ahead'):
    if name not in {'Dead Ahead','Wretched Front'}:
        return None
    if len(boards)!=4 or sorted(board.index for board in boards)!=[1,2,3,4]:
        return None
    found=[board for board in boards if title_matches(board.title,name)]
    # Carry the verified canonical map identity into voting, not noisy OCR.
    return Board(found[0].index,found[0].box,name) if len(found)==1 else None


def vip_target_matches(frame):
    """Confirm the actual hovered card; typed-query OCR is not a game outcome."""
    ocr=LocalOCR()
    card=frame.crop((635,350,752,398))
    return any(title_matches(ocr.read(sample)) for sample in (card,ink(card)))


def vote_prompt(frame,target=None):
    """Locate the generic E keycap, then read its caption at that position."""
    import re
    with Image.open(Path(__file__).resolve().parents[2]/'assets/ui_2191/interaction_e.png') as source:
        template=np.asarray(source.convert('L'))
    crop=frame.crop((750,340,1320,680))
    scores=cv2.matchTemplate(np.asarray(crop.convert('L')),template,cv2.TM_CCOEFF_NORMED)
    _,score,_,(x,y)=cv2.minMaxLoc(scores)
    wretched=target is not None and title_matches(target.title,'Wretched Front')
    if score<(.90 if wretched else .93):
        return False
    x+=750;y+=340
    if target is not None and not target.box[0]<=x+template.shape[1]/2<=target.box[2]:
        return False  # A neighbouring board can have the same generic Vote prompt.
    label=frame.crop((x-65,y+45,x+140,y+110)) if wretched else frame.crop((x-15,y+55,x+90,y+100))
    ocr=LocalOCR()
    return any('vote' in re.findall(r'[a-z]+',ocr.read(sample).casefold()) for sample in (label,ink(label)))


def map_vote_screen(frame):
    """Recover map-vote identity when a hovered button invalidates its template."""
    if frame.size!=(1920,991):
        return False
    ocr=LocalOCR()
    def matches(box,required,count_pattern=None,alternatives=(),red_dominant=False):
        crop=frame.crop(box)
        samples=[crop,ink(crop)]
        if red_dominant:
            pixels=np.asarray(crop.convert('RGB')).astype(np.int16)
            red=(pixels[:,:,0]>pixels[:,:,1]+35)&(pixels[:,:,0]>pixels[:,:,2]+35)
            samples.append(Image.fromarray((red*255).astype(np.uint8)))
        for text in (ocr.read(sample) for sample in samples):
            tokens=set(re.findall(r'[a-z]+',text.casefold()))
            if (required<=tokens
                    and (not alternatives or any(option<=tokens for option in alternatives))
                    and (count_pattern is None or re.search(count_pattern,text))):
                return True
        return False
    return (
        matches((680,75,1280,135),{'vote','for','a','map'})
        and matches((560,170,1370,225),{'vote','a','map','start','timer'},
                    alternatives=({'for'},{'gor'}),red_dominant=True)
        and matches((835,740,1100,818),{'ready'},r'\([01]\s*/\s*1\)')
        and matches((1100,740,1310,818),{'veto'},r'\([01]\s*/\s*1\)')
        and vote_players(frame)==1
    )


def _vip_prompt_evidence(frame,*,holiday=False):
    """Return the decision plus non-identifying template/caption scalars."""
    if frame.size!=(1920,991):
        return {'confirmed':False,'keycap_score':None,'literal_caption':False}
    with Image.open(Path(__file__).resolve().parents[2]/'assets/ui_2191/interaction_e.png') as source:
        template=np.asarray(source.convert('L'))
    # The native E keycap sits just below y=700 at the last safe VIP step.
    top,bottom=(340,930) if holiday else (340,755)
    crop=frame.crop((900,top,1720,bottom))
    scores=cv2.matchTemplate(np.asarray(crop.convert('L')),template,cv2.TM_CCOEFF_NORMED)
    _,score,_,(x,y)=cv2.minMaxLoc(scores)
    score=round(float(score),5)
    if score<.93:
        return {'confirmed':False,'keycap_score':score,'literal_caption':False}
    x+=900;y+=top
    label=frame.crop((x-60,y+58,x+140,y+96) if holiday else (x-80,y+55,x+180,y+105))
    ocr=LocalOCR()
    if any(''.join(ocr.read(sample).casefold().split())=='overridemap' for sample in (label,ink(label))):
        return {'confirmed':True,'keycap_score':score,'literal_caption':True}
    if holiday:
        # The late holiday animation puts the baseline just below the
        # short crop; the two observed frames still require literal text.
        label=frame.crop((x-70,y+62,x+155,y+112))
        exact=any(''.join(ocr.read(sample).casefold().split())=='overridemap'
                  for sample in (label,ink(label)))
        if not exact:
            # Some holiday poses clip the first glyph or pull in icon ink.
            # The complete literal caption fits in this anchored band.
            label=frame.crop((x-80,y+50,x+180,y+125))
            exact=''.join(ocr.read(ink(label)).casefold().split())=='overridemap'
            near_pose=1275<=x<=1290 and 450<=y<=465
            middle_pose=1308<=x<=1320 and 460<=y<=472
            midway_pose=1299<=x<=1301 and 466<=y<=468
            if not exact and (near_pose or middle_pose or midway_pose):
                # Reuse the same HUD trim at the measured oblique poses.
                trim=frame.crop((x-63,y+53,x+130,y+118))
                exact=''.join(ocr.read(ink(trim)).casefold().split())=='overridemap'
            if not exact and near_pose:
                # A near pose can still need original rather than binarized
                # pixels. Both reads continue to require the literal caption.
                tight=frame.crop((x-45,y+65,x+110,y+98))
                exact=any(''.join(ocr.read(sample).casefold().split())=='overridemap'
                          for sample in (label,tight))
        return {'confirmed':exact,'keycap_score':score,'literal_caption':exact}
    # On the late-step layout, nearby prompt text distorts whole-line OCR.
    # Keep both words literal and anchored to the detected E keycap.
    override=frame.crop((x-65,y+55,x+45,y+90))
    map_word=frame.crop((x+45,y+58,x+105,y+90))
    caption_exact=(
        any(''.join(ocr.read(sample).casefold().split())=='override' for sample in (override,ink(override)))
        and any(''.join(ocr.read(sample).casefold().split())=='map' for sample in (map_word,ink(map_word)))
    )
    return {'confirmed':caption_exact,'keycap_score':score,'literal_caption':bool(caption_exact)}


def vip_prompt(frame):
    """Require the actual Override Map proximity prompt before pressing E."""
    return _vip_prompt_evidence(frame)['confirmed']


def badge_is_one(frame,box):
    """Exact UI digit fallback: local OCR often omits a solitary numeral 1."""
    left,top,right,bottom=box
    width,height=right-left,bottom-top
    mask=ink(frame.crop((left+round(width*.25),top+round(height*.15),
                         right-round(width*.25),bottom-round(height*.15))))
    bounds=mask.getbbox()
    if bounds is None:
        return False
    glyph=mask.crop(bounds).resize((24,32)).point(lambda p:255 if p>127 else 0)
    folder=Path(__file__).resolve().parents[2]/'assets/ui_2191'
    for name in ('vote_one.png','vote_one_board4.png','vote_one_replay.png',
                 'vote_one_2200_clear.png','vote_one_2200_close.png','vote_one_oblique.png'):
        with Image.open(folder/name) as reference:
            reference=reference.convert('L').point(lambda p:255 if p>127 else 0)
            # A slightly different view angle can shift the normalized digit
            # by one pixel. Compare on padded canvases so no glyph pixels are
            # clipped while allowing only that small registration drift.
            registered_reference=Image.new('L',(28,36))
            registered_reference.paste(reference,(2,2))
            for dx in (-2,-1,0,1,2):
                for dy in (-2,-1,0,1,2):
                    registered=Image.new('L',(28,36))
                    registered.paste(glyph,(2+dx,2+dy))
                    if overlap(registered,registered_reference)>=.90:
                        return True
    return False


def solo_vote(frame):
    return vote_players(frame)==1


def vote_players(frame):
    import re
    if frame.size!=(1920,991):
        return None
    ocr=LocalOCR()
    values=[]
    boxes=((1450,85,1660,130),(1430,70,1680,145))
    # The current 2.19.2 header renders the leading 1 as a V in the narrow
    # crop on some frames. The wider crop can resolve it while appending nearby
    # OCR noise; conflicting valid counts remain uncertain.
    for box in boxes:
        text=''.join(ocr.read(frame.crop(box)).casefold().split())
        values.extend(int(value) for value in
                      re.findall(r'(?<![a-z0-9])players\(([0-6])/6\)(?![0-9])',text))
    if not values:
        # Low-contrast frames can lose the same count in both raw OCR crops.
        # Bounded grayscale thresholds recover only the literal 0..6/6 token.
        for box in boxes:
            gray=frame.crop(box).convert('L')
            for threshold in (140,170,200):
                image=gray.point(lambda value,cutoff=threshold:255 if value>cutoff else 0)
                text=''.join(ocr.read(image).casefold().split())
                found=re.findall(r'(?<![a-z0-9])players\(([0-6])/6\)(?![0-9])',text)
                if found:
                    values.extend(int(value) for value in found)
                    break
    return values[0] if values and len(set(values))==1 else None
