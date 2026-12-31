"""English-labelled orthographic diagnostic pictures and human-readable strategy."""
import numpy as np
from scipy import ndimage as ndi
from PIL import Image,ImageDraw,ImageFont


def picture(result,setup,samples,path):
    grid=setup['grid'];h=grid.height
    occupied=h>grid.bottom-1
    yy,xx=np.where(occupied)
    x0=max(0,int(xx.min())-15);x1=min(h.shape[1],int(xx.max())+16)
    y0=max(0,int(yy.min())-15);y1=min(h.shape[0],int(yy.max())+16)
    shape=(y1-y0,x1-x0);rgb=np.full((*shape,3),245,np.uint8)
    shade=np.clip(135+70*(h[y0:y1,x0:x1]-grid.bottom)/max(.001,grid.top-grid.bottom),110,215).astype(np.uint8)
    mask=occupied[y0:y1,x0:x1]
    rgb[mask]=np.repeat(shade[mask,None],3,axis=1)
    ps,ns,fs,areas,chosen,owner=samples
    small=np.array([i for i,c in enumerate(result.get('process_tools',result['input']['cutters'])) if c.get('kind','endmill')=='endmill' and c['diameter']<4])
    si=int(setup['id'][1:])-1
    use=(owner==si)&np.isin(chosen,small)
    q=ps[use]@grid.frame.T
    ij=np.rint((q[:,:2]-grid.origin)/grid.pitch).astype(int)-[x0,y0]
    good=(ij[:,0]>=0)&(ij[:,1]>=0)&(ij[:,0]<shape[1])&(ij[:,1]<shape[0])
    orange=np.zeros(shape,bool);orange[ij[good,1],ij[good,0]]=True
    orange=ndi.maximum_filter(orange,size=5)&mask
    rgb[orange]=[242,150,30]
    q=setup.get('residual_points',np.empty((0,3)))@grid.frame.T
    ij=np.rint((q[:,:2]-grid.origin)/grid.pitch).astype(int)-[x0,y0]
    good=(ij[:,0]>=0)&(ij[:,1]>=0)&(ij[:,0]<shape[1])&(ij[:,1]<shape[0])
    rgb[ij[good,1],ij[good,0]]=[220,25,30]
    base=Image.fromarray(rgb[::-1])
    scale=min(900/shape[1],780/shape[0]);size=(max(1,int(shape[1]*scale)),max(1,int(shape[0]*scale)))
    base=base.resize(size,Image.Resampling.NEAREST)
    canvas=Image.new('RGB',(1020,980),'white');left=(1020-size[0])//2;top=110
    canvas.paste(base,(left,top));draw=ImageDraw.Draw(canvas)
    try: font=ImageFont.truetype('arial.ttf',18);smallfont=ImageFont.truetype('arial.ttf',13)
    except OSError:font=ImageFont.load_default(size=18);smallfont=ImageFont.load_default(size=13)
    draw.text((22,15),result['name'],fill='black',font=font)
    draw.text((22,42),f"{setup['id']} spindle direction {np.round(setup['direction'],4).tolist()} | {result['verdict']}",fill='black',font=font)
    draw.text((22,70),'Grey: part   Red numbered: residual / sharp edge   Orange: small cutter',fill='black',font=smallfont)
    used=[]
    for issue in result['issues']:
        q=np.array(issue['point_mm'])@grid.frame.T
        ij=(q[:2]-grid.origin)/grid.pitch-[x0,y0]
        px=left+ij[0]*scale;py=top+(shape[0]-1-ij[1])*scale
        draw.ellipse((px-4,py-4,px+4,py+4),fill=(215,35,35))
        tx=max(5,min(980,px+8));ty=max(100,min(910,py-15))
        for _ in range(35):
            if not any(abs(tx-x)<24 and abs(ty-y)<16 for x,y in used):break
            ty+=16
            if ty>910:ty=110;tx+=30
        used.append((tx,ty));draw.line((px,py,tx,ty+7),fill=(200,60,60),width=1)
        draw.text((tx,ty),str(issue['id']),fill=(190,0,0),font=smallfont)
    draw.text((22,930),f"Grid {grid.pitch:g} mm; exact edge evidence + sampled sweep. Numbers refer to check.json.",fill='black',font=smallfont)
    draw.text((22,951),'Orthographic projection: hidden issues are also shown. Screening only; fixture and process review required.',fill='black',font=smallfont)
    canvas.save(path)


def strategy_markdown(r):
    lines=[f"# {r['name']}",'',f"**{r['verdict']}** — {r['validation']}.",'',
           'Spindle direction is the side facing up. Face and edge IDs refer to the imported STEP topology.',
           '', '| Setup | Side up | Cutter | Faces cut | Depth mm | Depth/D | Estimated min |',
           '|---|---|---|---|---:|---:|---:|']
    for row in r['strategy']:
        faces=', '.join(map(str,row['faces']))
        ratio='n/a' if row['depth_to_diameter'] is None else f"{row['depth_to_diameter']:.2f}"
        minutes='See ROUTE.md' if row['estimated_minutes'] is None else f"{row['estimated_minutes']:.2f}"
        lines.append(f"| {row['setup']} | {row['side_up']} | {row['cutter']} | {faces} | {row['depth_mm']:.2f} | {ratio}{' WARNING' if row['warning'] else ''} | {minutes} |")
    total='See part.json / ROUTE.md for both complete one-part stock routes.' if r['estimated_cutting_minutes'] is None else f"Estimated cutting-only total: {r['estimated_cutting_minutes']:.2f} min."
    lines+=['',total,'',
            r.get('timing_assumption','Planning assumptions; see rates.json and ROUTE.md.'),
            '',f"Residual: {r['remaining_material']['volume_mm3']:.6g} mm³ robust sampled volume; {r['remaining_material']['uncertain_skin_volume_mm3']:.6g} mm³ in sampling skin." if r['remaining_material'] else 'Volume integration not run.',
            '', '## Numbered places','']
    for issue in r['issues']:
        lines.append(f"- {issue['id']}: {issue['kind']}, at {[round(x,4) for x in issue['point_mm']]} mm"+(f", edge {issue['edge']}, R0, length {issue['length_mm']:.4g} mm." if 'edge' in issue else f", volume {issue.get('volume_mm3',0):.6g} mm³."))
    lines+=['','## Questions only','']+[f'- {q}' for q in r['optimisation_questions']]
    if r.get('drill_options'):
        lines+=['','## Through-drill alternatives','',
                'These fixed-axis alternatives include a 118-degree tip and shank/holder check. Their time is not added to the milling-only estimate.','',
                '| Setup | Face | Tool | Tip depth mm |','|---|---:|---|---:|']
        lines += [f"| {d['setup']} | {d['face']} | {d['tool']} | {d['total_tip_depth_mm']:.2f} |" for d in r['drill_options']]
    lines+=['',r.get('thread_status','')]
    lines+=['','## Turning and thin sections','',str(r['turning'].get('suggestion') or 'No coaxial turning recommendation.')]
    if r['turning'].get('credited'):
        lines+=['External turning credited using a W1, R0 blade, 8 mm radial extension, 12 mm wide holder. Assumed turning Vc=180 m/min, 5000 rpm cap, feed=0.03 mm/rev, radial ap=0.5 mm. Milling-only residual is retained in check.json.']
    else:lines+=['Turning tool access has not been verified and does not reduce the reported milling residual.']
    for wall in r['thin_sections']:lines.append(f"- Thin section: {wall['thickness_mm']:.3g} mm at {wall['point_mm']}; {wall['method']}.")
    lines+=['','## Limits','']+[f'- {s}' for s in r['limitations']]
    return '\n'.join(lines)+'\n'


def turning_picture(result,sid,path):
    t=result['turning'];z=np.array(t['profile_z_mm']);r=np.array(t['profile_radius_mm']);s=np.array(t['swept_radius_mm'])
    image=Image.new('RGB',(1020,680),'white');draw=ImageDraw.Draw(image)
    try:font=ImageFont.truetype('arial.ttf',19)
    except OSError:font=ImageFont.load_default(size=19)
    scale=min(850/max(z.max()-z.min(),1),430/(2*r.max()))
    x=85+(z-z.min())*scale;y=350-r*scale
    polygon=list(zip(x,y))+list(zip(x[::-1],350+r[::-1]*scale))
    draw.polygon(polygon,fill=(175,180,185),outline=(70,70,70))
    for xx,rr,ss in zip(x,r,s):
        if ss-rr>.025:draw.line((xx,350-rr*scale,xx,350-ss*scale),fill='red',width=2)
    draw.line((55,350,970,350),fill=(65,100,170),width=1)
    draw.text((22,20),result['name']+' | '+sid+' | '+result['verdict'],fill='black',font=font)
    draw.text((22,53),'External turning profile. Spindle axis '+str(t['axis']),fill='black',font=font)
    draw.text((22,590),'Grey: part   Red: radial residual   Blue: rotation axis',fill='black',font=font)
    draw.text((22,620),'Assumed W1 R0 blade, 8 mm radial extension, 12 mm holder. Workholding not checked.',fill='black',font=font)
    image.save(path)
