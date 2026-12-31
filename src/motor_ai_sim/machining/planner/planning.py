"""One-part route estimates. All process choices/rates are explicitly assumed."""
import math
import numpy as np

def interval(value,rates):
    return {'low':value*rates['range_factors']['low'],'nominal':value,'high':value*rates['range_factors']['high']}

def mill_time(volume,area,diameter,rates):
    m=rates['milling'];rpm=min(m['rpm_cap'],1000*m['vc_m_min']/(math.pi*diameter))
    fz=rates.get('finish_fz_by_diameter',{}).get(str(int(diameter)),m['fz_mm'])
    feed=rpm*m['teeth']*fz;ap=min(m['ap_cap_mm'],diameter*m['ap_D_fraction']);ae=diameter*m['ae_D_fraction']
    mrr=feed*ap*ae;finish_rate=feed*m['finish_feed_fraction']*diameter*m['finish_stepover_D_fraction']
    return {'rough_min':volume/mrr,'finish_min':area/finish_rate,'mrr_mm3_min':mrr,'finish_rate_mm2_min':finish_rate,
            'rpm':rpm,'feed_mm_min':feed,'ap_mm':ap,'ae_mm':ae}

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
