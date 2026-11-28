#!/usr/bin/env python3
"""Motivational CloudStudio — Wikimedia speeches to vertical MP4 on a cloud runner.

Dependencies: Python 3.11+, ffmpeg + ffprobe; faster-whisper for missing captions.
Actual speaker media downloads happen at runtime on an internet-connected machine.
Demo/smoke test: python3 make_video.py --self-test (NO real speakers).
"""
from __future__ import annotations
import argparse
import hashlib
import html
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from dataclasses import dataclass

ROOT = pathlib.Path(__file__).resolve().parent
CACHE = ROOT / 'cache'
OUTPUT = ROOT / 'output'
LOGS = ROOT / 'logs'
API = 'https://commons.wikimedia.org/w/api.php'
USER_AGENT = 'MotivationalCloudStudio/1.2 (https://github.com/hugheslyn485-hub/motivational-cloudstudio; archival video editing project)'
WHITE = '&H00FFFFFF'
GOLD = '&H005BD5FF'  # ASS uses BGR
HIGHLIGHT = {'BRAVE','FUTURE','YOU','HARD','BELIEVE','CAN','DON\'T','GIVE','UP','WIN','STRENGTH','COURAGE','GOAL','CHOICE'}

class StudioError(RuntimeError): pass


def require_bin(name):
    path = shutil.which(name)
    if not path:
        raise StudioError(f'Missing {name}. Install FFmpeg on Mac: brew install ffmpeg')
    return path


def command(cmd, label=''):
    if label: print(f'  -> {label}', flush=True)
    res = subprocess.run([str(x) for x in cmd], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    if res.returncode:
        raise StudioError(f'{label} failed (exit {res.returncode}):\n{res.stderr[-2200:]}')
    return res.stdout


def get_json(url):
    data = fetch_bytes(url, max_bytes=5_000_000)
    return json.loads(data.decode('utf-8-sig'))


class WikimediaRateLimit(StudioError):
    """Respect explicit server throttling; do not hammer an alternate file URL."""


def retry_after_seconds(headers):
    """Retry-After can be seconds or a HTTP-date; None means unspecified."""
    value = headers.get('Retry-After') if headers is not None else None
    if value is None:
        return None
    try:
        return max(0, int(value.strip()))
    except (ValueError, AttributeError):
        pass
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return max(0, int((date - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        return None


def request(url):
    return urllib.request.Request(url, headers={
        'User-Agent': USER_AGENT, 'Accept': '*/*', 'Accept-Encoding': 'identity',
    })


def http_failure(error, attempt, attempts):
    """Return retry delay or raise a meaningful error if throttling persists."""
    host = urllib.parse.urlparse(error.url).hostname or 'the source host'
    if error.code == 429:
        delay = retry_after_seconds(error.headers)
        # Repeating immediately on another Commons URL hits the same limit.
        # Follow moderate waits; a long Retry-After requires a later new run.
        if delay is None:
            delay = 60
        if delay > 120 or attempt + 1 >= attempts:
            raise WikimediaRateLimit(
                f'HTTP 429 from {host}; server Retry-After={error.headers.get("Retry-After", "not provided")}. '
                'The runner is rate limited. Do not retry this job immediately; '
                'try again later or use a separately licensed, approved source host.'
            ) from error
        print(f'  Wikimedia 429: honouring Retry-After; sleeping {delay}s before another attempt.', flush=True)
        return delay
    if error.code in (401, 403, 404):
        raise StudioError(f'Source returned HTTP {error.code} from {host}: {error.reason}') from error
    if attempt + 1 >= attempts:
        raise StudioError(f'HTTP {error.code} from {host}: {error.reason}') from error
    return min(30, 5 * (2 ** attempt))


def fetch_bytes(url, max_bytes=15_000_000, attempts=3):
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request(url), timeout=45) as res:
                data = res.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise StudioError(f'Unexpectedly large response from {url[:90]}')
                return data
        except urllib.error.HTTPError as e:
            time.sleep(http_failure(e, attempt, attempts))
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt + 1 == attempts:
                raise StudioError(f'Cannot download from {urllib.parse.urlparse(url).hostname}: {e}') from e
            time.sleep(5 * (2 ** attempt))


def fetch_file(url, target, expected_bytes=None, attempts=3):
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + '.partial')
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request(url), timeout=90) as res, temp.open('wb') as out:
                if res.headers.get('Content-Type','').startswith('text/html'):
                    raise StudioError('Server returned an HTML page instead of the video file')
                while True:
                    block = res.read(1024 * 1024)
                    if not block: break
                    out.write(block)
            if temp.stat().st_size < 100_000:
                raise StudioError(f'Suspiciously small video: {temp.stat().st_size} bytes')
            if expected_bytes is not None and temp.stat().st_size != expected_bytes:
                raise StudioError(f'Incomplete original file: expected {expected_bytes}, got {temp.stat().st_size}')
            temp.replace(target)
            return
        except urllib.error.HTTPError as e:
            temp.unlink(missing_ok=True)
            time.sleep(http_failure(e, attempt, attempts))
        except (urllib.error.URLError, OSError, TimeoutError, StudioError) as e:
            temp.unlink(missing_ok=True)
            print('  download problem:', str(e)[:180], flush=True)
            if attempt + 1 == attempts:
                raise StudioError(f'Could not download {target.name} after {attempts} attempts') from e
            time.sleep(5 * (2 ** attempt))

def commons_info(name):
    query = {'action':'query', 'format':'json', 'formatversion':'2',
             'prop':'imageinfo', 'iiprop':'url|size|mime|extmetadata|sha1', 'titles':'File:'+name}
    data = get_json(API+'?'+urllib.parse.urlencode(query))
    pages = data.get('query',{}).get('pages',[])
    info = pages[0].get('imageinfo',[None])[0] if pages else None
    if not info or not info.get('url'):
        raise StudioError(f'Commons original media not found: {name}')
    meta = info.get('extmetadata', {})
    short = html.unescape(re.sub('<[^>]*>', '', meta.get('LicenseShortName',{}).get('value',''))).strip()
    return {'url':info['url'], 'size':info.get('size'), 'mime':info.get('mime'), 'license_api':short,
            'sha1':info.get('sha1',''), 'source_title': name}


def check_rights(source, info):
    recorded = info.get('license_api','').lower().replace('-', ' ').strip()
    expected = source['license'].lower()
    if expected == 'us public domain':
        if not any(x in recorded for x in ('public domain','pd usgov','pd us','pd nasa','pd old')):
            raise StudioError(f'License check needs review for {source["file"]}: Commons API said {recorded!r}')
    elif expected == 'cc by 3.0':
        if not ('by' in recorded and '3.0' in recorded and not any(term in recorded.split() for term in ('nc', 'nd'))):
            raise StudioError(f'License check needs review for {source["file"]}: Commons API said {recorded!r}')
    else:
        raise StudioError('Only manually reviewed PD-US and CC BY 3.0 sources are accepted in this project.')


def transcoded_video_url(original_url, file_name, resolution):
    """Wikimedia's documented upload/transcoded file path. Fallback original on 404.

    .../commons/a/ab/File.webm -> .../commons/transcoded/a/ab/File.webm/File.webm.480p.vp9.webm
    """
    parsed = urllib.parse.urlparse(original_url)
    path = parsed.path
    prefix = '/wikipedia/commons/'
    if prefix not in path or not path.lower().endswith(('.webm','.ogv','.ogg')):
        return None
    bucket = path.split(prefix,1)[1].rsplit('/',1)[0]
    # urlquote file name from API original URL, not a manually guessed filename
    encoded_name = path.rsplit('/',1)[-1]
    newpath = f'/wikipedia/commons/transcoded/{bucket}/{encoded_name}/{encoded_name}.{resolution}p.vp9.webm'
    return urllib.parse.urlunparse((parsed.scheme,parsed.netloc,newpath,'','',''))


def probe(path):
    raw = command([require_bin('ffprobe'), '-v','error', '-show_entries',
                   'format=duration:stream=codec_type,width,height,codec_name',
                   '-of','json',path], 'Inspect '+path.name)
    x = json.loads(raw)
    return {'duration':float(x.get('format',{}).get('duration') or 0),
            'video':next((s for s in x.get('streams',[]) if s.get('codec_type')=='video'),None),
            'audio':next((s for s in x.get('streams',[]) if s.get('codec_type')=='audio'),None)}


def acquire(source_id, source, original_only=False):
    # cache keyed by source ID: no arbitrary URL sources or downloaded copyrighted videos
    saved = CACHE / (source_id + '_media.mkv')
    if saved.exists() and saved.stat().st_size > 100_000:
        p=probe(saved)
        if p['duration']>5 and p['video'] and p['audio']:
            return saved
        saved.unlink()
    info = commons_info(source['file'])
    check_rights(source, info)
    (LOGS / (source_id + '_source.json')).write_text(json.dumps({**info, **source},indent=2),encoding='utf-8')
    urls = []
    if not original_only:
        t = transcoded_video_url(info['url'], source['file'], source.get('resolution',480))
        if t: urls.append((t,None))
    urls.append((info['url'],info.get('size')))
    errors=[]
    for url, expected in urls:
        try:
            print('Downloading',source_id, '[transcode]' if expected is None else '[original]',flush=True)
            incoming = CACHE / (source_id + '_incoming' + ('.webm' if 'webm' in url else '.ogv'))
            fetch_file(url,incoming,expected_bytes=expected)
            p = probe(incoming)
            if p['duration']<5 or not p['video'] or not p['audio']:
                raise StudioError(f'Download lacks valid video/audio: {url}')
            incoming.rename(saved)  # ffprobe and ffmpeg detect by content, Matroska extension is just cache marker
            return saved
        except WikimediaRateLimit:
            # Both URLs use the same Wikimedia upload host; changing URL does not
            # reset a rate limit. Preserve the real reason in the Actions log.
            raise
        except StudioError as e:
            errors.append(str(e)[:220])
    raise StudioError('All authorised download methods failed for '+source_id+': '+'; '.join(errors))


@dataclass
class Caption:
    start:float
    end:float
    text:str


def seconds(timestamp):
    h,m,rest = timestamp.replace('.',',').split(':')
    s,ms=rest.split(',')
    return int(h)*3600+int(m)*60+int(s)+int((ms+'000')[:3])/1000


def srt_parse(data):
    pattern=re.compile(r'(?m)^(?:\d+\s*\n)?(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})[^\n]*\n(.*?)(?=\n\s*\n|\Z)',re.S)
    captions=[]
    for a,b,contents in pattern.findall(data.replace('\r\n','\n')):
        cleaned=' '.join(re.sub(r'<[^>]*>','',contents).split()).strip()
        cleaned=re.sub(r'^(?:Mrs\. Obama|President Obama|President Reagan|[A-Za-z ]+):\s*','',cleaned)
        cleaned=re.sub(r'\s*\([^)]{1,60}\)\s*',' ',cleaned).strip()
        if cleaned and re.search('[A-Za-z]',cleaned) and not cleaned.startswith('['):
            captions.append(Caption(seconds(a),seconds(b),cleaned))
    return captions


def captions_for(source_id, source):
    cached = CACHE/(source_id+'.srt')
    if not cached.exists() or cached.stat().st_size < 300:
        title = 'TimedText:'+source['file']+'.en.srt'
        url = 'https://commons.wikimedia.org/w/index.php?'+urllib.parse.urlencode({'title':title,'action':'raw'})
        content = fetch_bytes(url).decode('utf-8-sig')
        if '-->' not in content:
            raise StudioError(f'No Commons English SRT for {source_id}. Video cut aborted to avoid fake captions.')
        cached.write_text(content,encoding='utf-8')
    lines=srt_parse(cached.read_text(encoding='utf-8'))
    if len(lines)<10: raise StudioError(f'Failed to parse SRT for {source_id}: {len(lines)} cues')
    return lines


def transcript_chunks(words, max_words=5, max_seconds=2.1):
    """Convert ASR word timestamps to short readable caption cues."""
    chunks = []
    current = []
    for w in words:
        token = str(w.get('word', '')).strip()
        start, end = float(w['start']), float(w['end'])
        if not token or end <= start:
            continue
        if current and (len(current) >= max_words or end-current[0][0] > max_seconds):
            chunks.append(Caption(current[0][0], current[-1][1], ' '.join(x[2] for x in current)))
            current = []
        current.append((start, end, token))
    if current:
        chunks.append(Caption(current[0][0], current[-1][1], ' '.join(x[2] for x in current)))
    return chunks


def transcribe_missing(source_id, source_video, clips, model):
    """Transcribe only chosen extracts (not entire long archive videos).

    Timings are converted back to the video's original timeline so the normal
    caption renderer remains source-aligned. The original voice is NEVER replaced.
    """
    folder = CACHE / 'asr'
    folder.mkdir(parents=True, exist_ok=True)
    all_cues = []
    for i, clip in enumerate(clips):
        duration = clip['out']-clip['in']
        wav = folder / f'{source_id}_{i}.wav'
        command([require_bin('ffmpeg'), '-nostdin','-y','-v','error',
                 '-ss',f'{clip["in"]:.3f}','-i',source_video,
                 '-t',f'{duration:.3f}', '-vn', '-ac','1','-ar','16000',
                 '-c:a','pcm_s16le',wav], f'Transcribe segment {source_id}-{i+1}')
        pieces, _ = model.transcribe(str(wav), language='en', beam_size=5,
                                     vad_filter=False, word_timestamps=True,
                                     condition_on_previous_text=False)
        for part in pieces:
            if part.words:
                entries = [{'start':max(0,w.start)+clip['in'],
                            'end':min(duration,w.end)+clip['in'],
                            'word':w.word} for w in part.words if w.start is not None and w.end is not None]
                all_cues.extend(transcript_chunks(entries))
            elif part.text.strip():
                all_cues.append(Caption(part.start+clip['in'],part.end+clip['in'],part.text.strip()))
        wav.unlink(missing_ok=True)
    if not all_cues:
        raise StudioError(f'Speech transcription returned no words for {source_id}')
    return all_cues


def anchor_present(cues, clip):
    combined=' '.join(c.text for c in cues if c.end>=clip['in']-0.15 and c.start<=clip['out']+0.15)
    normalize=lambda s:re.sub('[^a-z0-9]+',' ',s.lower()).strip()
    return normalize(clip['anchor']) in normalize(combined)


def assert_anchor(cues, clip):
    # Presence of the quote is a safety/quality guard: never fabricate missing quotes.
    combined=' '.join(c.text for c in cues if c.end>=clip['in']-0.15 and c.start<=clip['out']+0.15)
    norm=lambda s: re.sub('[^a-z0-9]+',' ',s.lower()).strip()
    if norm(clip['anchor']) not in norm(combined):
        raise StudioError(f'QUOTE MISMATCH: {clip["anchor"]!r} not found in source captions. Refusing silent wrong quote.')


def ass_escape(text):
    return text.replace('\\','\\\\').replace('{','(').replace('}',')')


def ass_time(secs):
    ticks=max(0,int(round(secs*100)))
    return f'{ticks//360000}:{(ticks//6000)%60:02d}:{(ticks//100)%60:02d}.{ticks%100:02d}'


def words_to_chunks(words, max_words=5, max_chars=26):
    chunks=[]; current=[]
    for w in words:
        if current and (len(current)>=max_words or len(' '.join(current+[w]))>max_chars):
            chunks.append(current); current=[]
        current.append(w)
    if current:chunks.append(current)
    return chunks


def line_with_emphasis(words):
    result=[]
    for w in words:
        plain=re.sub('[^A-Z\']','',w.upper())
        if plain in HIGHLIGHT:
            result.append('{\\c'+GOLD+'}'+ass_escape(w.upper())+'{\\c'+WHITE+'}')
        else: result.append(ass_escape(w.upper()))
    return ' '.join(result)


def make_ass(plan, subtitles, work, width=1080, height=1920):
    # Only actual source subtitle words; segment timing tied to original SRT timestamps.
    # 5-word kinetic captions + small unobtrusive speaker ID.
    primary=round(height/1920*74)
    name_size=round(height/1920*40)
    margin_v=round(height*.25)
    header = f'''[Script Info]\nTitle: Motivational AutoStudio\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Caption,Arial,{primary},{WHITE},{WHITE},&H00111111,&H84000000,-1,0,0,0,100,100,0,0,1,4,1,2,40,40,{margin_v},1\nStyle: Name,Arial,{name_size},&H00EEEEEE,&H00EEEEEE,&H00202020,&H66000000,0,0,0,0,100,100,0,0,1,2,0,8,30,30,{round(height*.13)},1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'''
    lines=[header]
    elapsed=0.0
    for clip in plan['clips']:
        source=plan['sources'][clip['source']]
        length=clip['out']-clip['in']
        name=ass_escape(source['speaker'])
        lines.append(f'Dialogue: 1,{ass_time(elapsed)},{ass_time(elapsed+length)},Name,,0,0,0,,{{\\fad(250,250)}}{name}\n')
        for cue in subtitles[clip['source']]:
            a=max(cue.start,clip['in']); b=min(cue.end,clip['out'])
            if b-a < 0.16: continue
            words=cue.text.split()
            if not words:continue
            chunks=words_to_chunks(words)
            total_weight=sum(max(1,len(' '.join(ch))) for ch in chunks)
            cursor=a
            for ci,chunk in enumerate(chunks):
                weight=max(1,len(' '.join(chunk)))
                d=(b-a)*weight/total_weight
                chunk_end=b if ci==len(chunks)-1 else min(b,cursor+d)
                if chunk_end-cursor < .16:continue
                # short pop on captions, but no fake audio, no UI labels
                text='{\\fad(90,60)}'+line_with_emphasis(chunk)
                lines.append(f'Dialogue: 2,{ass_time(elapsed+cursor-clip["in"])},{ass_time(elapsed+chunk_end-clip["in"])},Caption,,0,0,0,,{text}\n')
                cursor=chunk_end
        elapsed+=length
    path=work/'captions.ass'
    path.write_text(''.join(lines),encoding='utf-8')
    return path


def video_segment(source_video, clip, ix, work, width=1080, height=1920, fps=30):
    seg=work/f'segment_{ix:02d}.mp4'
    # Reusing matching segment only in identical plan, matching config is handled via cache reset.
    filt=f'fps={fps},scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,eq=contrast=1.055:saturation=0.88,format=yuv420p'
    duration=clip['out']-clip['in']
    cmd=[require_bin('ffmpeg'),'-nostdin','-y','-hide_banner','-loglevel','error',
         '-ss',f'{clip["in"]:.3f}','-i',source_video, '-t',f'{duration:.3f}',
         '-map','0:v:0','-map','0:a:0', '-vf',filt,'-af',
         'highpass=f=85,lowpass=f=11000,aresample=48000',
         '-r',fps,'-c:v','libx264','-preset','veryfast','-crf',21,'-pix_fmt','yuv420p',
         '-c:a','aac','-b:a','160k','-ar',48000,'-ac',2,'-movflags','+faststart',seg]
    command(cmd,f'Render speech {ix+1}')
    p=probe(seg)
    if not p['audio'] or not p['video'] or abs(p['duration']-duration)>.22:
        raise StudioError(f'Segment {ix+1} invalid: {p}')
    return seg


def make_music(seconds_total, filename, rate=48000):
    """Original cinematic cue: restrained opening, rhythmic build, final resolution.

    Synthesised from waveforms and deterministic noise; no copyrighted music sampled.
    """
    import array, wave, random
    random.seed(27)
    nframes=int(math.ceil(seconds_total+1)*rate)
    chords=[[110.0,164.81,220.0],[98.0,146.83,196.0],
            [130.81,164.81,261.63],[110.0,164.81,220.0]]
    # 90 BPM: low pulse becomes more prominent after the first 20 seconds.
    beat=60/90
    with wave.open(str(filename),'wb') as wf:
        wf.setnchannels(1);wf.setsampwidth(2);wf.setframerate(rate)
        for pos in range(0,nframes,4096):
            chunk=array.array('h')
            for i in range(pos,min(nframes,pos+4096)):
                t=i/rate
                section=min(3,int(t//16))
                f=chords[section]
                fade_in=min(1,t/2)
                fade_out=min(1,max(0,(seconds_total+1-t))/2)
                rise=.43+.57*min(1,t/seconds_total)
                # Airy string-like pad and warm octave bass.
                pad=sum(math.sin(2*math.pi*hz*t + math.sin(t*.13)*.17) for hz in f)/3
                sub=.30*math.sin(2*math.pi*(f[0]/2)*t)
                # A repeating softly plucked melody appears during the build.
                note_index=int(t/(beat/2))%8
                note=[0,1,2,1,2,1,0,1][note_index]
                note_age=t%(beat/2)
                pluck=(.10 if t<19 else .22)*math.exp(-note_age*7)*math.sin(2*math.pi*f[note]*2*t)
                # Repeating sub-kick, without sampled external percussion.
                kick_age=t%beat
                kick_level=0 if t<12 else (.16 if t<34 else .27)
                kick=kick_level*math.exp(-kick_age*17)*math.sin(2*math.pi*(47+21*math.exp(-kick_age*15))*kick_age)
                # Gentle harmonic movement rather than monotonous volume.
                motion=.87+.13*math.sin(2*math.pi*t/(beat*4))
                val=.25*fade_in*fade_out*rise*(motion*(pad+sub)+pluck+kick)
                chunk.append(int(max(-1,min(1,val))*32767))
            wf.writeframesraw(chunk.tobytes())


def compose(plan, sources, subtitles, width=1080,height=1920,fps=30,out_name='Motivational_Edit_001.mp4'):
    work=CACHE/'working'
    if work.exists():shutil.rmtree(work)
    work.mkdir(parents=True)
    clips=plan['clips']
    total=sum(c['out']-c['in'] for c in clips)
    if not 60<=total<=65: raise StudioError(f'Plan duration must be 60–65s, got {total:.2f}s')
    caption_file=make_ass(plan,subtitles,work,width,height)
    paths=[video_segment(sources[c['source']],c,i,work,width,height,fps) for i,c in enumerate(clips)]
    concatlist=work/'concat.txt'
    concatlist.write_text(''.join("file '"+str(p).replace("'", "'\\''")+"'\n" for p in paths),encoding='utf-8')
    combined=work/'combined.mp4'
    command([require_bin('ffmpeg'),'-nostdin','-y','-hide_banner','-loglevel','error',
             '-f','concat','-safe','0','-i',concatlist,'-c','copy', combined], 'Combine seven speaker moments')
    music=work/'original_cinematic_score.wav'
    make_music(total,music)
    OUTPUT.mkdir(parents=True,exist_ok=True)
    final=OUTPUT/out_name
    # Sidechain compressor: speech dynamically lowers music; separate limiter prevents clipping.
    audiograph='[0:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=1.2[speech];[1:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.21[bed];[bed][speech]sidechaincompress=threshold=0.027:ratio=5:attack=15:release=300[music];[speech][music]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.92[a]'
    # FFmpeg ass path can contain apostrophes/colons: use relative work dir with simple filename.
    # Burn caption after concat so exact source time remains aligned.
    cmd=[require_bin('ffmpeg'),'-nostdin','-y','-hide_banner','-loglevel','error',
         '-i',combined,'-i',music,'-filter_complex',
         f'[0:v]ass={caption_file.name}:fontsdir=.[v];'+audiograph,
         '-map','[v]','-map','[a]','-t',f'{total:.3f}',
         '-c:v','libx264','-preset','fast','-crf',20,'-pix_fmt','yuv420p','-r',fps,
         '-c:a','aac','-b:a','192k','-ar','48000','-ac','2','-movflags','+faststart',final]
    # captions.ass lives in working directory
    old_cwd=os.getcwd()
    try:
        os.chdir(work)
        command(cmd,'Burn dynamic authentic captions + original score')
    finally:
        os.chdir(old_cwd)
    status=probe(final)
    if not status['video'] or not status['audio']:
        raise StudioError('Final file has no video/audio streams')
    if status['video'].get('width')!=width or status['video'].get('height')!=height:
        raise StudioError('Final aspect ratio wrong: '+str(status))
    if not (60<=status['duration']<=65):
        raise StudioError('Final duration outside 60–65 seconds: '+str(status))
    # Decode whole MP4 to ensure no corrupt chunks / empty video frames
    command([require_bin('ffmpeg'),'-nostdin','-v','error','-i',final,'-f','null','-'], 'Validate finished MP4 decodes')
    OUTPUT.joinpath('EXPORT_REPORT.json').write_text(json.dumps({
        'result':'technically_valid_review_required', 'file':str(final), 'duration_seconds':round(status['duration'],2),
        'width':width,'height':height,'clips':len(clips),
        'sha256':hashlib.sha256(final.read_bytes()).hexdigest(),
        'note':'Technical playback only. Visually and audibly review captions, framing, and rights before posting.'},indent=2),encoding='utf-8')
    return final


def production(original=False):
    plan=json.loads((ROOT/'plan.json').read_text(encoding='utf-8'))
    CACHE.mkdir(exist_ok=True); LOGS.mkdir(exist_ok=True); OUTPUT.mkdir(exist_ok=True)
    print('=== Motivational AutoStudio: real archive source project ===',flush=True)
    print('Source files will be obtained directly from Wikimedia Commons on this computer.',flush=True)
    sources={}; captions={}; source_methods={}; needs_asr=[]
    for key, info in plan['sources'].items():
        sources[key] = acquire(key, info, original_only=original)
        try:
            captions[key] = captions_for(key, info)
            source_methods[key] = 'Wikimedia English SRT'
        except StudioError as exc:
            print(f'  English SRT not available for {key}: {exc}; using local speech recognition.',flush=True)
            needs_asr.append(key)
    if needs_asr:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise StudioError('Missing captions require faster-whisper. Install with pip install -r requirements.txt') from exc
        model = WhisperModel('base.en', device='cpu', compute_type='int8', cpu_threads=2)
        for key in needs_asr:
            relevant=[c for c in plan['clips'] if c['source']==key]
            captions[key] = transcribe_missing(key, sources[key], relevant, model)
            source_methods[key] = 'automatic speech transcription (requires human review)'
    for clip in plan['clips']:
        if source_methods[clip['source']] == 'Wikimedia English SRT':
            assert_anchor(captions[clip['source']],clip)
        elif not anchor_present(captions[clip['source']], clip):
            # ASR can mishear names/words. Still render true audio/video, but flag the quote for review.
            print('  WARNING: ASR did not detect expected phrase: '+clip['anchor'], flush=True)
    OUTPUT.joinpath('CAPTION_METHODS.json').write_text(json.dumps(source_methods,indent=2),encoding='utf-8')
    credits=['Edited excerpts from the following source recordings. Edits involve shortening, portrait cropping, captions and music.','']
    for key,info in plan['sources'].items():
        credits.append(f'{info["speaker"]}: {info["file"]}\nBy: {info["credit"]}. License on Commons: {info["license"]}. Source: {info["page"]}')
        if info['license']=='CC BY 3.0': credits.append('CC BY 3.0: https://creativecommons.org/licenses/by/3.0/ (credit and changes required)')
        credits.append('')
    credits.append('US public-domain descriptions do not guarantee the same status in every jurisdiction. Content originality on TikTok is a separate matter. No endorsement implied.')
    credits.append('Automated transcription, if used, should be manually reviewed for caption accuracy before social publication.')
    OUTPUT.joinpath('CREDITS_AND_RIGHTS.txt').write_text('\n'.join(credits),encoding='utf-8')
    target=compose(plan,sources,captions)
    print('\nRENDER PASSED TECHNICAL CHECKS (editorial review still needed):',target,flush=True)
    if sys.platform=='darwin':
        subprocess.run(['open',str(target)],check=False)


def self_test():
    """Offline integration test of video pipeline. It is intentionally NOT a real-speaker video."""
    print('=== Offline FFmpeg/ASS integration smoke test (synthetic footage only) ===')
    CACHE.mkdir(exist_ok=True); LOGS.mkdir(exist_ok=True); OUTPUT.mkdir(exist_ok=True)
    fixture=CACHE/'selftest_video.mp4'
    command([require_bin('ffmpeg'),'-nostdin','-y','-hide_banner','-loglevel','error',
             '-f','lavfi','-i','testsrc2=size=640x360:rate=12',
             '-f','lavfi','-i','sine=frequency=250:sample_rate=48000',
             '-t','3.1','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',
             '-c:a','aac','-shortest',fixture], 'Generate temporary synthetic fixture')
    captions={'demo':[Caption(0,0.9,'It is your moment'),Caption(.9,2.1,'Do not give up'),Caption(2.1,3,'You can do it')]}
    demo={'sources':{'demo':{'speaker':'SYNTHETIC TEST ONLY'}},
          'clips':[{'source':'demo','in':0,'out':3.0,'anchor':'Do not give up'} for i in range(21)]}
    assert_anchor(captions['demo'],demo['clips'][0])
    output=compose(demo,{'demo':fixture},captions,width=360,height=640,fps=12,out_name='TECHNICAL_TEST_ONLY.mp4')
    print('Self-test verified:', output)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test',action='store_true',help='Offline synthetic footage test; NOT actual speaker montage')
    parser.add_argument('--original',action='store_true',help='Use full-resolution Commons originals instead of smaller transcodes')
    args=parser.parse_args()
    try:
        require_bin('ffmpeg');require_bin('ffprobe')
        if args.self_test:self_test()
        else:production(original=args.original)
    except Exception as e:
        print('\nERROR: '+str(e),file=sys.stderr,flush=True)
        print('The program did not label any incomplete video as finished.',file=sys.stderr)
        return 1
    return 0

if __name__=='__main__':sys.exit(main())
