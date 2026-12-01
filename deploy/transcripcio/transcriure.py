#!/usr/bin/env python3
"""Ordinador de transcripció del SIO.

Pregunta a la intranet si hi ha gravacions de reunions pendents, les baixa, les transcriu
(Whisper), separa qui parla (pyannote, si hi ha token de Hugging Face), dona nom a les veus
a partir de les presentacions de l'inici i en fa un esborrany d'acta amb un model local
(Ollama). Tot es fa en aquest ordinador: no s'envia res a serveis de fora.

El llança cada 10 minuts el temporitzador sio-transcripcio.timer (vegeu instalar.sh).
Configuració: ~/.config/sio-transcripcio/config (URL, CLAU, HF_TOKEN, ...).
Ús manual:  transcriure.py          → processa el que hi hagi pendent
            transcriure.py --prova  → només comprova la connexió i diu què hi ha pendent
"""
import fcntl
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

CONFIG = os.path.expanduser('~/.config/sio-transcripcio/config')
BLOQUEIG = os.path.expanduser('~/.cache/sio-transcripcio.lock')


def llegir_config():
    conf = {'URL': 'https://sio.icm.csic.es', 'CLAU': '', 'HF_TOKEN': '', 'MODEL_WHISPER': 'large-v3-turbo',
            'MODEL_LLM': 'qwen2.5:7b', 'OLLAMA': 'http://127.0.0.1:11434', 'IDIOMA_ACTA': 'ca',
            'FILS': str(max(1, (os.cpu_count() or 4) - 2))}
    if os.path.exists(CONFIG):
        for linia in open(CONFIG, encoding='utf-8'):
            linia = linia.strip()
            if linia and not linia.startswith('#') and '=' in linia:
                k, v = linia.split('=', 1)
                conf[k.strip()] = v.strip().strip('"').strip("'")
    return conf


CONF = llegir_config()


def log(*a):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)


# ---------- Intranet ----------
def peticio(metode, ruta, dades=None, desar_a=None, temps=120):
    cos = json.dumps(dades).encode() if dades is not None else None
    req = urllib.request.Request(CONF['URL'].rstrip('/') + ruta, data=cos, method=metode, headers={
        'Authorization': 'Bearer ' + CONF['CLAU'], 'X-Maquina': socket.gethostname(),
        'Content-Type': 'application/json', 'User-Agent': 'sio-transcripcio/1'})
    with urllib.request.urlopen(req, timeout=temps) as r:
        if desar_a:
            with open(desar_a, 'wb') as f:
                while True:
                    bloc = r.read(1 << 20)
                    if not bloc:
                        break
                    f.write(bloc)
            return None
        return json.loads(r.read() or b'null')


ESTAT = {'aid': None, 'progres': ''}


def avisar(aid, progres, comencar=False):
    ESTAT.update(aid=aid, progres=progres)
    try:
        peticio('POST', f'/api/transcripcion/{aid}/estado', {'progreso': progres, 'empezar': comencar})
    except Exception as e:  # no és greu
        log('no es pot avisar del progrés:', e)


def batec():
    """Cada 2 minuts torna a dir per on va: si l'ordinador s'apaga, la intranet ho nota i la
    gravació es torna a oferir a la propera vegada."""
    while True:
        time.sleep(120)
        if ESTAT['aid']:
            try:
                peticio('POST', f"/api/transcripcion/{ESTAT['aid']}/estado", {'progreso': ESTAT['progres']})
            except Exception:
                pass


# ---------- Ollama (model local per a noms i esborrany) ----------
def ollama(missatges, json_format=False, context=8192, maxim=2048):
    # maxim: límit de paraules generades (tokens), perquè el model no es quedi escrivint sense parar
    cos = {'model': CONF['MODEL_LLM'], 'messages': missatges, 'stream': False, 'keep_alive': '10m',
           'options': {'temperature': 0.2, 'num_ctx': context, 'num_thread': int(CONF['FILS']), 'num_predict': maxim,
                       'repeat_penalty': 1.15}}
    if json_format:
        cos['format'] = 'json'
    req = urllib.request.Request(CONF['OLLAMA'].rstrip('/') + '/api/chat', data=json.dumps(cos).encode(),
                                 headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=3 * 3600) as r:
        return json.loads(r.read())['message']['content']


def ollama_disponible():
    try:
        with urllib.request.urlopen(CONF['OLLAMA'].rstrip('/') + '/api/tags', timeout=5) as r:
            models = [m['name'] for m in json.loads(r.read()).get('models', [])]
        return any(m == CONF['MODEL_LLM'] or m.split(':')[0] == CONF['MODEL_LLM'] for m in models)
    except Exception:
        return False


# Paraules que surten sovint a les reunions del SIO (es poden canviar amb VOCABULARI= a la configuració)
VOCABULARI = ('Pelagia, ICM, CSIC, SIO, ICATMAR, boia Somorrostro, fondeig, fondejos, CTD, ADCP, Aquadopp, SAMI-pH, '
              'Sea-Bird, datalogger, CR1000X, LoggerNet, NetCDF, ERDDAP, Nextcloud, intranet, BlueLab, campanya, '
              'pressupost, fungibles, inventariable, Hespérides, Sarmiento de Gamboa, roseta, Niskin, salinòmetre.')

IDIOMES = {'ca': 'català', 'es': 'castellà', 'en': 'anglès'}


def text_amb_veus(segments, noms, fins=None):
    linies, anterior = [], None
    for s in segments:
        if fins is not None and s['inicio'] > fins:
            break
        qui = noms.get(s['hablante'], s['hablante']) or '?'
        if qui != anterior:
            linies.append(f"\n[{qui}] {s['texto']}")
            anterior = qui
        else:
            linies[-1] += ' ' + s['texto']
    return ''.join(linies).strip()


def noms_de_les_veus(segments, acta):
    """Les persones es presenten a l'inici: el model relaciona cada veu amb un nom."""
    veus = sorted({s['hablante'] for s in segments if s['hablante']})
    if len(veus) < 1:
        return {}
    inici = text_amb_veus(segments, {}, fins=360)
    assistents = ', '.join(acta['asistentes'] + ([acta['otros_asistentes']] if acta['otros_asistentes'] else []))
    prompt = (
        "Aquí tens l'inici de la transcripció d'una reunió. Cada intervenció porta l'etiqueta de la veu "
        f"({', '.join(veus)}). Al començament els assistents es presenten (p. ex. «Sóc la Nina, del SIO»).\n"
        f"Assistents previstos: {assistents or 'desconeguts'}.\n\n"
        "Digues quin nom correspon a cada veu, NOMÉS si es dedueix clarament de les presentacions "
        "(si no, posa \"\"). Fes servir el nom complet de la llista d'assistents si hi coincideix. "
        'Respon només amb JSON, per exemple {"Veu 1": "Nina Hoareau", "Veu 2": ""}.\n\n' + inici)
    try:
        resposta = json.loads(ollama([{'role': 'user', 'content': prompt}], json_format=True))
        return {v: str(resposta.get(v) or '').strip() for v in veus if isinstance(resposta, dict)}
    except Exception as e:
        log('no s\'han pogut deduir els noms:', e)
        return {}


SEGMENTS_PER_LOT = 30  # fragments que es tradueixen alhora


def traduir_al_catala(aid, segments):
    """La transcripció sempre en català: Whisper transcriu tal com es parla (castellà i català
    barrejats, que és el més fiable) i el model local tradueix al català el que no ho és.
    L'original es guarda a cada fragment ('original'). Si un lot no es pot traduir, es queda com era."""
    if CONF.get('TRADUIR', '1') == '0' or not segments:
        return
    lots = [segments[i:i + SEGMENTS_PER_LOT] for i in range(0, len(segments), SEGMENTS_PER_LOT)]
    for k, lot in enumerate(lots, 1):
        avisar(aid, f'traduint al català ({k}/{len(lots)})')
        entrada = [s['texto'] for s in lot]
        prompt = (
            "Tradueix al català cadascun d'aquests fragments de la transcripció d'una reunió (llenguatge oral, castellà i català barrejats). "
            "Si un fragment ja és en català, deixa'l igual. Mantén els noms propis, les sigles, les xifres i el to oral; "
            "no resumeixis, no ajuntis fragments i no hi afegeixis res. "
            f'Respon només amb JSON: {{"t": [...]}} amb exactament {len(entrada)} textos, en el mateix ordre.\n\n'
            + json.dumps(entrada, ensure_ascii=False))
        try:
            r = json.loads(ollama([{'role': 'user', 'content': prompt}], json_format=True, context=8192, maxim=3500))
            t = r.get('t') if isinstance(r, dict) else None
            if isinstance(t, list) and len(t) == len(lot):
                for s, x in zip(lot, t):
                    x = str(x or '').strip()
                    if x and x != s['texto']:
                        s['original'] = s['texto']
                        s['texto'] = x
            else:
                log(f'  lot {k}: la traducció no quadra; es deixa com estava')
        except Exception as e:
            log(f'  lot {k}: no s\'ha pogut traduir:', e)


PARAULES_PER_TROS = 1400  # uns 10 minuts de reunió


def trossos(segments):
    """La reunió en trossos d'uns 10 minuts (per no perdre detalls en resumir)."""
    blocs, actual, n = [], [], 0
    for s in segments:
        actual.append(s)
        n += len(s['texto'].split())
        if n >= PARAULES_PER_TROS:
            blocs.append(actual)
            actual, n = [], 0
    if actual:
        blocs.append(actual)
    return blocs


def minut(seg):
    return f"{int(seg['inicio'] // 60)}:{int(seg['inicio'] % 60):02d}"


def esborrany_acta(aid, segments, noms, acta):
    """Esborrany de l'acta en dos passos: (1) notes detallades de cada tros de ~10 min,
    (2) l'acta a partir de totes les notes. Així no es perden temes, xifres ni tasques
    (un model petit, si ho ha de resumir tot d'una vegada, se'n deixa molts)."""
    idioma = IDIOMES.get(CONF['IDIOMA_ACTA'], 'català')
    assistents = ', '.join(acta['asistentes'] + ([acta['otros_asistentes']] if acta['otros_asistentes'] else []))
    cap = (f"Reunió del Servei d'Enginyeria Oceanogràfica (SIO) de l'ICM-CSIC: {acta['titulo']} ({acta['fecha']})"
           f"{' · projecte ' + acta['proyecto'] if acta['proyecto'] else ''}. Assistents: {assistents or 'desconeguts'}.")
    blocs = trossos(segments)
    notes = []
    for i, b in enumerate(blocs, 1):
        avisar(aid, f"escrivint l'esborrany ({i}/{len(blocs) + 1})")
        text = text_amb_veus(b, noms)
        prompt = (
            f"{cap}\nAquest és el tros {i} de {len(blocs)} de la transcripció (del minut {minut(b[0])} al {minut(b[-1])}). "
            f"Fes-ne NOTES DETALLADES en {idioma}, en forma de llista amb guions, sense deixar-te res important:\n"
            "- TEMES: cada tema que es parla, amb els detalls concrets (xifres, imports, dates, noms d'equips, llocs, problemes, opcions).\n"
            "- ACORDS: el que es decideix.\n"
            "- TASQUES: què s'ha de fer, QUI (només si es diu o es dedueix clarament; poden ser diverses persones; si no, «sense responsable») i QUAN (si es diu).\n"
            "- PENDENT: dubtes o temes que queden oberts.\n"
            "No t'inventis res. Si un tros de la transcripció no s'entén, ignora'l.\n\nTRANSCRIPCIÓ:\n" + text)
        try:
            notes.append(f"[Minuts {minut(b[0])}–{minut(b[-1])}]\n" + ollama([{'role': 'user', 'content': prompt}], context=8192, maxim=1200))
        except Exception as e:
            log(f'  tros {i}: no s\'han pogut fer les notes:', e)
    avisar(aid, f"escrivint l'esborrany ({len(blocs) + 1}/{len(blocs) + 1})")
    totes = '\n\n'.join(notes)
    prompt = (
        f"Ets el secretari de la reunió. {cap}\n"
        f"A partir de les NOTES de cada part de la reunió, escriu l'acta completa en {idioma}.\n"
        "Format: HTML senzill, sense <html> ni <body>, amb aquestes seccions:\n"
        "<h2>Ordre del dia</h2> (llista <ol> de TOTS els temes tractats)\n"
        "<h2>Desenvolupament</h2> (un <h3> per tema i paràgrafs <p> amb el que es va dir, amb les xifres, dates i noms que hi surten)\n"
        "<h2>Acords</h2> (llista <ul>)\n"
        "<h2>Tasques</h2> (llista <ul>: tasca — responsable(s) — termini)\n"
        "<h2>Temes pendents</h2> (llista <ul>, si n'hi ha)\n"
        "MOLT IMPORTANT: no ometis cap tema, acord, xifra, data ni tasca de les notes; ajunta els que es repeteixen. "
        "No t'inventis res i no assignis responsables que no surtin a les notes.\n\nNOTES:\n" + totes)
    html = ollama([{'role': 'user', 'content': prompt}], context=min(32768, max(8192, int(len(totes) / 3) + 6144)), maxim=4000)
    html = re.sub(r'^```(?:html)?\s*|\s*```\s*$', '', html.strip())
    # Tasques en format de llista per omplir la taula de tasques de l'acta
    tasques = []
    try:
        r = json.loads(ollama([{'role': 'user', 'content': (
            "Extreu TOTES les tasques d'aquesta acta. Respon només amb JSON: "
            '{"tareas": [{"texto": "...", "responsable": "Nom1, Nom2 (o buit si no es diu)", "fecha": "AAAA-MM-DD o buit"}]}. '
            "No posis cap responsable que no surti a l'acta. Si no hi ha tasques, llista buida.\n\n" + html)}], json_format=True, context=12288, maxim=1500))
        for t in (r.get('tareas') or [])[:80]:
            if isinstance(t, dict) and str(t.get('texto', '')).strip():
                data = str(t.get('fecha') or '')
                resp = str(t.get('responsable') or '').strip()
                if resp.lower() in ('sense responsable', 'sin responsable', 'none', 'n/a', '-'):
                    resp = ''
                tasques.append({'texto': str(t['texto']).strip()[:500], 'responsable': resp[:300],
                                'fecha': data if re.fullmatch(r'\d{4}-\d{2}-\d{2}', data) else '', 'hecha': False})
    except Exception as e:
        log('no s\'han pogut extreure les tasques:', e)
    return json.dumps({'html': html, 'tareas': tasques}, ensure_ascii=False)


# ---------- Transcripció ----------
def carregar_audio(fitxer):
    """L'àudio com a mostres a 16 kHz, mono. Amb ffmpeg si hi és (el més robust); si no, amb
    el lector de faster-whisper (PyAV), esquivant l'opció que les versions noves de PyAV ja no accepten."""
    import shutil
    import subprocess
    import numpy as np
    if shutil.which('ffmpeg'):
        r = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', fitxer, '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'],
                           capture_output=True)
        if r.returncode == 0 and r.stdout:
            return np.frombuffer(r.stdout, dtype=np.float32).copy()
        log('  ffmpeg no ha pogut llegir l\'àudio:', r.stderr.decode(errors='replace')[-300:])
    import av
    if not getattr(av.open, '_sio', False):
        original = av.open

        def obrir(*a, **k):
            k.pop('metadata_errors', None)
            return original(*a, **k)
        obrir._sio = True
        av.open = obrir
    from faster_whisper import decode_audio
    return decode_audio(fitxer, sampling_rate=16000)


def transcriure(p, fitxer):
    from faster_whisper import WhisperModel
    aid = p['id']
    audio = carregar_audio(fitxer)
    durada = len(audio) / 16000 or 1
    avisar(aid, 'transcrivint 0 %')
    model = WhisperModel(CONF['MODEL_WHISPER'], device='cpu', compute_type='int8', cpu_threads=int(CONF['FILS']))
    # Els noms dels assistents ajuden Whisper a escriure'ls bé
    # Context per a Whisper: noms dels assistents i paraules del SIO (així les escriu bé)
    pista = ('Reunió del Servei d\'Enginyeria Oceanogràfica (SIO) de l\'ICM-CSIC. Assistents: '
             + ', '.join(p['acta']['asistentes'] + ([p['acta']['otros_asistentes']] if p['acta'].get('otros_asistentes') else []))
             + '. ' + CONF.get('VOCABULARI', VOCABULARI))
    # Si l'acta diu l'idioma, no se'l deixa endevinar (si no, salta d'idioma a mitja frase)
    idioma = p['acta'].get('idioma') or ''
    opcions = {'language': idioma, 'multilingual': False} if idioma else {'multilingual': True}
    segs, info = model.transcribe(audio, beam_size=5, vad_filter=True, initial_prompt=pista, **opcions,
                                  condition_on_previous_text=False)
    segments, darrer = [], 0
    for s in segs:
        segments.append({'inicio': s.start, 'fin': s.end, 'hablante': '', 'texto': s.text.strip()})
        if time.time() - darrer > 60:
            avisar(aid, f'transcrivint {min(99, int(100 * s.end / durada))} %')
            darrer = time.time()
    del model
    return audio, segments, info.language


def carregar_pipeline_veus():
    """Model per separar qui parla (pyannote). Compatible amb pyannote 4 (token=) i 3 (use_auth_token=)."""
    try:
        import torchaudio
        if not hasattr(torchaudio, 'list_audio_backends'):  # torchaudio ≥ 2.9 ja no la té (pyannote 3 la crida)
            torchaudio.list_audio_backends = lambda: ['soundfile']
    except ImportError:
        pass
    from pyannote.audio import Pipeline
    model = CONF.get('MODEL_VEUS') or 'pyannote/speaker-diarization-3.1'
    try:
        return Pipeline.from_pretrained(model, token=CONF['HF_TOKEN'])
    except TypeError:
        return Pipeline.from_pretrained(model, use_auth_token=CONF['HF_TOKEN'])


def separar_veus(aid, audio, segments):
    if not CONF['HF_TOKEN']:
        return segments
    avisar(aid, 'separant les veus')
    import numpy as np
    import torch
    torch.set_num_threads(int(CONF['FILS']))
    pipeline = carregar_pipeline_veus()
    res = pipeline({'waveform': torch.from_numpy(np.asarray(audio, dtype=np.float32)).unsqueeze(0), 'sample_rate': 16000})
    # pyannote 4 torna un objecte amb .speaker_diarization; pyannote 3, directament l'anotació
    diar = getattr(res, 'speaker_diarization', res)
    torns = [(t.start, t.end, qui) for t, _, qui in diar.itertracks(yield_label=True)]
    etiquetes = {}
    for _, _, qui in sorted(torns):
        etiquetes.setdefault(qui, f'Veu {len(etiquetes) + 1}')
    for s in segments:
        sol = {}
        for a, b, qui in torns:
            encavalcament = min(b, s['fin']) - max(a, s['inicio'])
            if encavalcament > 0:
                sol[qui] = sol.get(qui, 0) + encavalcament
        if sol:
            s['hablante'] = etiquetes[max(sol, key=sol.get)]
    return segments


def processar(p):
    aid = p['id']
    log(f"gravació {aid}: «{p['acta']['titulo']}» ({p['duracion'] // 60} min)")
    avisar(aid, 'baixant l\'àudio', comencar=True)
    with tempfile.TemporaryDirectory(prefix='sio-') as tmp:
        fitxer = os.path.join(tmp, f"audio.{p['formato'] or 'webm'}")
        peticio('GET', f'/api/transcripcion/{aid}/audio', desar_a=fitxer, temps=1800)
        inici = time.time()
        audio, segments, idioma = transcriure(p, fitxer)
        log(f'  transcrit en {int(time.time() - inici) // 60} min ({len(segments)} fragments, idioma {idioma})')
        try:
            segments = separar_veus(aid, audio, segments)
        except Exception as e:
            log('  no s\'han pogut separar les veus:', e)
        del audio
    noms, esborrany = {}, ''
    if segments and ollama_disponible() and any(s['hablante'] for s in segments):
        avisar(aid, 'posant nom a les veus')
        noms = noms_de_les_veus(segments, p['acta'])
    if segments and ollama_disponible():
        traduir_al_catala(aid, segments)
    try:
        peticio('POST', f'/api/transcripcion/{aid}/resultado',
                {'segmentos': segments, 'hablantes': noms, 'idioma': idioma, 'parcial': True}, temps=600)
        log('  transcripció pujada; ara l\'esborrany de l\'acta')
    except Exception as e:
        log('  no s\'ha pogut pujar la transcripció parcial:', e)
    if segments and ollama_disponible():
        avisar(aid, "escrivint l'esborrany de l'acta")
        try:
            esborrany = esborrany_acta(aid, segments, noms, p['acta'])
        except Exception as e:
            log("  no s'ha pogut fer l'esborrany:", e)
    elif segments:
        log(f"  Ollama o el model {CONF['MODEL_LLM']} no hi són: només transcripció")
    peticio('POST', f'/api/transcripcion/{aid}/resultado',
            {'segmentos': segments, 'hablantes': noms, 'idioma': idioma, 'borrador': esborrany}, temps=600)
    log(f'  fet en {int(time.time() - inici) // 60} min')


def main():
    if not CONF['CLAU']:
        sys.exit(f'Falta la CLAU a {CONFIG}')
    os.makedirs(os.path.dirname(BLOQUEIG), exist_ok=True)
    bloqueig = open(BLOQUEIG, 'w')
    try:
        fcntl.flock(bloqueig, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log('ja hi ha una transcripció en marxa')
        return
    try:
        pendents = peticio('GET', '/api/transcripcion/pendientes')
    except urllib.error.HTTPError as e:
        sys.exit('La intranet no accepta la clau (genereu-ne una de nova a Actes de reunió)' if e.code == 401 else f'Error de la intranet: {e}')
    except Exception as e:
        log('sense connexió amb la intranet:', e)
        return
    if '--prova' in sys.argv:
        print(f"Connexió correcta amb {CONF['URL']}. Gravacions pendents: {len(pendents)}")
        print('Model local per a l\'acta:', 'disponible' if ollama_disponible() else f"NO disponible ({CONF['MODEL_LLM']})")
        print('Separar veus:', 'sí' if CONF['HF_TOKEN'] else 'no (sense HF_TOKEN)')
        return
    threading.Thread(target=batec, daemon=True).start()
    for p in pendents:
        try:
            processar(p)
        except Exception as e:
            log(f"  error amb la gravació {p['id']}:", e)
            try:
                peticio('POST', f"/api/transcripcion/{p['id']}/resultado", {'error': str(e)[:900]})
            except Exception:
                pass
        ESTAT['aid'] = None


if __name__ == '__main__':
    main()
