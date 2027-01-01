"""One-part route estimates. All process choices/rates are explicitly assumed."""
import math
import numpy as np

def interval(value,rates):
    return {'low':value*rates['range_factors']['low'],'nominal':value,'high':value*rates['range_factors']['high']}

def mill_time(volume,area,diameter,rates,tool=None,mode='rough'):
    m=rates['milling'];tool=tool or {};machine=rates.get('machine',{})
    published=bool(tool.get('cutting_source') and tool.get('vc_m_min') and tool.get('fz_mm'))
    vc=tool['vc_m_min'] if published else m['vc_m_min']
    fz=tool['fz_mm'] if published else rates.get('finish_fz_by_diameter',{}).get(str(int(diameter)),m['fz_mm'])
    finish_published=bool(published and tool.get('finish_cutting_source') and tool.get('finish_vc_m_min') and tool.get('finish_fz_mm'))
    if mode=='finish':
        vc=tool['finish_vc_m_min'] if finish_published else vc
        fz=tool['finish_fz_mm'] if finish_published else fz*float(m['finish_feed_fraction'])
    teeth=tool.get('teeth') or m['teeth']
    rpm=min(machine.get('rpm_max',m['rpm_cap']),1000*vc/(math.pi*diameter))
    speed_below_minimum=rpm<machine.get('rpm_min',0)
    # Running at the minimum increases Vc: flag the assumption and retain the
    # chip load and power limit rather than silently returning zero time.
    rpm=max(rpm,machine.get('rpm_min',0))
    feed=rpm*teeth*fz;ap=min(m['ap_cap_mm'],diameter*m['ap_D_fraction'],tool.get('flute_length') or m['ap_cap_mm'])
    ae=diameter*m['ae_D_fraction']
    if mode=='finish':
        ap=min(ap,float(tool.get('finish_ap_mm') or rates.get('roughing',{}).get('rest_skin_mm',.2)),
               float(rates.get('roughing',{}).get('rest_skin_mm',.2)))
        ae=min(ae,float(tool.get('finish_ae_mm') or diameter*m['finish_stepover_D_fraction']))
    original_ae=ae
    from ..catalogue import material_group
    group=material_group(rates['material'])
    kc=machine.get('specific_cutting_force_N_mm2',{}).get(group,2100. if group=='steel' else 800.)
    efficiency=machine.get('efficiency',.8);limit=machine.get('spindle_power_kw',2.2)
    requested_power=feed*ap*ae*kc/(60e6*efficiency)
    factor=min(1.,limit/max(requested_power,1e-12))
    ae=max(original_ae*.1,original_ae*factor)
    feed_factor=min(1.,limit/max(feed*ap*ae*kc/(60e6*efficiency),1e-12));feed*=feed_factor
    mrr=feed*ap*ae;power=mrr*kc/(60e6*efficiency)
    finish_rate=feed*ae if mode=='finish' else feed*m['finish_feed_fraction']*diameter*m['finish_stepover_D_fraction']
    return {'rough_min':volume/mrr,'finish_min':area/finish_rate,'mrr_mm3_min':mrr,'finish_rate_mm2_min':finish_rate,
            'rpm':rpm,'feed_mm_min':feed,'ap_mm':ap,'ae_mm':ae,'power_kw':power,
            'power_feed_factor':feed_factor,'power_ae_factor':ae/original_ae,
            'specific_cutting_force_N_mm2':kc,'efficiency':efficiency,'power_source':'assumed',
            'cutting_source':((str(tool.get('finish_cutting_source'))+
                ('' if tool.get('finish_ap_mm') and tool.get('finish_ae_mm') else '; assumed allowance/engagement')) if finish_published else
                'planner assumed finish mode: rough Vc, material rates milling.finish_feed_fraction, '
                'milling.finish_stepover_D_fraction, roughing.rest_skin_mm') if mode=='finish' else
                (tool.get('cutting_source') if published else 'default_rates.json (assumed)'),
            'rough_cutting_source':tool.get('cutting_source') if published else 'default_rates.json (assumed)',
            'cutting_data_assumed':not (finish_published and tool.get('finish_ap_mm') and tool.get('finish_ae_mm')) if mode=='finish' else not published,
            'cutting_mode':mode,'rpm_minimum_override':speed_below_minimum}


def public_part(data):
    """Server-side projection example: strip every monetary field, not CSS hiding."""
    def clean(x):
        if isinstance(x,list):return [clean(v) for v in x]
        if isinstance(x,dict):return {k:clean(v) for k,v in x.items() if not any(t in k.lower() for t in ('cost','eur','currency','price','rates_snapshot','rates_uri'))}
        return x
    return clean(data)

def route(data,check,model,triangles,rates):
    try:from .stock_routes import make_route
    except ImportError:from stock_routes import make_route
    return make_route(data,check,model,triangles,rates)


def drill_feed(diameter,rates,tool=None):
    tool=tool or {};machine=rates.get('machine',{});base=rates['drilling']
    published=tool.get('cutting_source') and tool.get('vc_m_min') and tool.get('fz_mm') and tool.get('teeth')
    vc=tool['vc_m_min'] if published else base['vc_m_min']
    feed_rev=tool['fz_mm']*tool['teeth'] if published else base['feed_mm_rev']
    rpm=min(machine.get('rpm_max',base['rpm_cap']),base['rpm_cap'],1000*vc/(math.pi*diameter))
    rpm=max(rpm,machine.get('rpm_min',0));feed=rpm*feed_rev
    from ..catalogue import material_group
    group=material_group(rates['material'])
    kc=machine.get('specific_cutting_force_N_mm2',{}).get(group,2100 if group=='steel' else 800)
    maximum_mrr=machine.get('spindle_power_kw',2.2)*60e6*machine.get('efficiency',.8)/kc
    return rpm,min(feed,maximum_mrr/(math.pi*(diameter/2)**2))
