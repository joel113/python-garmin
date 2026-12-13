"""Local FIT/GPX training summaries, independent of persistence and the UI."""
from datetime import datetime
import math
from pathlib import Path

import fitparse
from defusedxml import ElementTree

from garmin_library.geometry import point_time, distance_between, gps_discontinuity

VERSION = 1


def finite(value, low=0, high=1e9):
    try:
        number = float(value)
        return number if math.isfinite(number) and low <= number <= high else None
    except (ValueError, TypeError):
        return None


def timestamp(value):
    return point_time(str(value)) if value is not None else None


def summarize_source(path):
    """Keep sensor samples including indoor records; retain only compact summaries."""
    samples, laps, timer, steps = [], [], [], []
    session_start=None
    if Path(path).suffix.lower() == '.fit':
        fit = fitparse.FitFile(str(path))
        for message in fit.get_messages():
            get = message.get_value
            if message.name == 'record':
                lat, lon = get('position_lat'), get('position_long')
                samples.append({'t':timestamp(get('timestamp')), 'hr':finite(get('heart_rate'),1,250),
                    'power':finite(get('power'),0,3000),'cadence':finite(get('cadence'),0,300),
                    'speed':finite(get('enhanced_speed') if get('enhanced_speed') is not None else get('speed'),0,55),
                    'alt':finite(get('enhanced_altitude') if get('enhanced_altitude') is not None else get('altitude'),-1000,10000),
                    'gps':(lat*180/2**31,lon*180/2**31) if lat is not None and lon is not None else None})
            elif message.name == 'session':
                session_start=timestamp(get('start_time'))
            elif message.name == 'event' and str(get('event')) == 'timer':
                timer.append((timestamp(get('timestamp')),str(get('event_type'))))
            elif message.name == 'lap':
                laps.append({'start':str(get('start_time') or ''),'duration_s':finite(get('total_timer_time')),
                    'intensity':str(get('intensity') or ''),'trigger':str(get('lap_trigger') or ''),
                    'heart_rate':finite(get('avg_heart_rate'),1,250),'power':finite(get('avg_power'),0,3000)})
            elif message.name == 'workout_step':
                steps.append(str(get('intensity') or ''))
    else:
        root = ElementTree.parse(path).getroot()
        part=0
        for point in root.iter():
            if point.tag.rsplit('}',1)[-1]=='trkseg':part+=1
            if point.tag.rsplit('}',1)[-1] not in ('trkpt','rtept'):
                continue
            values={element.tag.rsplit('}',1)[-1].lower():element.text for element in point.iter() if element is not point}
            samples.append({'part':part,'t':timestamp(values.get('time')),'hr':finite(values.get('hr') or values.get('heartrate'),1,250),
                'power':finite(values.get('power') or values.get('watts'),0,3000),
                'cadence':finite(values.get('cad') or values.get('cadence'),0,300),
                'speed':finite(values.get('speed'),0,55),'alt':finite(values.get('ele'),-1000,10000),
                'gps':(float(point.get('lat')),float(point.get('lon')))})
    if session_start is not None:
        samples=[s for s in samples if s['t'] is not None and s['t']>=session_start]
    events=sorted((t,kind) for t,kind in timer if t is not None)
    event_index=0; active=True; elapsed=0.; ascent=0.; stopped=0.; edges=[]
    weighted={key:[0.,0.] for key in ('hr','power','cadence','speed')}
    start=next((s['gps'] for s in samples if s['gps']),None)
    end=next((s['gps'] for s in reversed(samples) if s['gps']),None)
    for previous,current in zip(samples,samples[1:]):
        a,b=previous['t'],current['t']
        if previous.get('part')!=current.get('part') or a is None or b is None or not 0 < b-a <= 30:
            continue
        while event_index<len(events) and events[event_index][0]<=a:
            active=events[event_index][1]=='start';event_index+=1
        if not active or (event_index<len(events) and events[event_index][0]<b):
            continue
        dt=b-a; elapsed+=dt
        speed=previous['speed']
        if previous['gps'] and current['gps']:
            before=(*previous['gps'],a);after=(*current['gps'],b)
            if not gps_discontinuity(before,after):
                if speed is None:speed=distance_between(before,after)/dt
                if previous['alt'] is not None and current['alt'] is not None:
                    # Ignore abrupt altitude changes as sensor/GPS artefacts.
                    delta=current['alt']-previous['alt']
                    if 0<delta<20:ascent+=delta
        if speed is not None and speed<0.8:stopped+=dt
        for key in weighted:
            value=speed if key=='speed' else previous[key]
            if value is not None:
                weighted[key][0]+=value*dt;weighted[key][1]+=dt
        edges.append([dt,previous['hr'],previous['power']])
    # Histograms allow zone settings to change without rereading every FIT file.
    hist={source:{} for source in ('hr','power')}
    for dt,hr,power in edges:
        for key,value in (('hr',hr),('power',power)):
            if value is not None:
                bin_value=str(value);hist[key][bin_value]=hist[key].get(bin_value,0)+dt
    repetitions=max((sum(a in ('active','interval') and b in ('rest','recovery') for a,b in zip(effort,effort[1:]))
        for effort in ([lap['intensity'] for lap in laps],steps)),default=0)
    return {'version':VERSION,'active_measured_s':elapsed,'ascent_m':ascent,
        'stop_fraction':stopped/elapsed if elapsed else None,
        'loop':distance_between(start,end)<300 if start and end else None,
        'means':{key:total/seconds if seconds else None for key,(total,seconds) in weighted.items()},
        'coverage':{key:seconds/elapsed if elapsed else 0 for key,(_,seconds) in weighted.items()},
        'histograms':hist,'laps':laps,'explicit_interval_repetitions':repetitions,
        'record_count':len(samples),'warnings':[] if elapsed else ['No continuous timed samples available.']}


def zone_summary(features,profile,duration_s):
    if profile is None:return {'status':'unavailable','reason':'Configure personal zones for this sport and activity date.'}
    source=profile['preferred_source']
    for candidate in (source,'power' if source=='heart_rate' else 'heart_rate'):
        bounds=profile.get(candidate)
        key='hr' if candidate=='heart_rate' else 'power'
        histogram=features.get('histograms',{}).get(key,{})
        if not bounds or not histogram:continue
        buckets=[0.]*5
        for value,seconds in histogram.items():
            zone=sum(float(value)>=boundary for boundary in bounds)
            buckets[zone]+=seconds
        valid=sum(buckets)
        denominator=max(features.get('active_measured_s',0),duration_s or 0)
        coverage=valid/denominator if denominator else 0
        if coverage<0.7:continue
        highest=max(range(5),key=lambda i:buckets[i]);fraction=buckets[highest]/valid
        return {'status':'available','source':candidate,'profile_id':profile['id'],'coverage':coverage,
            'seconds':buckets,'dominant_fraction':fraction,'label':'zone-'+str(highest+1) if fraction>=0.7 else 'mixed'}
    return {'status':'unavailable','reason':'Insufficient sensor coverage (70% required) or missing configured source.'}
