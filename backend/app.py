import hashlib
import hmac
import json as json_lib
import os
import re
import secrets
import smtplib
import sqlite3
import shutil
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
from collections import defaultdict, deque
from datetime import date, timedelta
from email.message import EmailMessage
from functools import wraps

from flask import Flask, jsonify, redirect, request, send_from_directory, session
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

# Configuración por variables de entorno (no hay credenciales en el código):
#   SIO_SECRET_KEY           clave para firmar la cookie de sesión
#   SIO_ADMIN_USER           usuario administrador de la intranet (los demás usuarios
#                            se crean desde la intranet y se guardan en la base de datos)
#   SIO_ADMIN_PASSWORD_HASH  hash de su contraseña, generado con:
#       python -c "from werkzeug.security import generate_password_hash as g; print(g('LA_CONTRASEÑA'))"
#   SIO_SMTP_HOST            servidor de correo para el formulario de contacto
#   SIO_SMTP_PORT            puerto (por defecto 25)
#   SIO_SMTP_STARTTLS=1      usar STARTTLS
#   SIO_SMTP_USER / SIO_SMTP_PASSWORD   solo si el servidor pide autenticación
#   SIO_SMTP_FROM            remitente de los correos (por defecto el destinatario)
#   SIO_CONTACTO_DESTINO     destinatario de las consultas (por defecto sio@icm.csic.es)
#   SIO_COOKIE_SEGURA=1      la cookie de sesión solo viaja por HTTPS (activar con el certificado)
#   SIO_DB_PATH              ruta de la base de datos (por defecto sio_inventario.db junto a este archivo)
#   SIO_FOTOS_DIR            carpeta de las fotos del diario (por defecto fotos/ junto a la base de datos)
#   SIO_URL_PUBLICA          adreça de la web als enllaços dels correus (per defecte https://sio.icm.csic.es)
#   FLASK_DEBUG=1            activa el modo debug (nunca en el servidor)
app = Flask(__name__)
# Detrás de Nginx: la IP real del usuario llega en X-Forwarded-For
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.config.update(
    SECRET_KEY=os.environ.get('SIO_SECRET_KEY'),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.environ.get('SIO_COOKIE_SEGURA') == '1',
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    MAX_CONTENT_LENGTH=40 * 1024 * 1024,  # subida de fotos del diario
)
ADMIN_USER = os.environ.get('SIO_ADMIN_USER')
ADMIN_PASSWORD_HASH = os.environ.get('SIO_ADMIN_PASSWORD_HASH')

# Sin CORS: la web y la API van por el mismo dominio (Nginx en producción,
# proxy de Vite en desarrollo)


def login_configurado():
    return bool(app.config['SECRET_KEY'])


# Mientras un usuario tenga que cambiar la contraseña (primer acceso o contraseña
# puesta por un administrador), solo puede usar estas rutas
RUTAS_SIN_CAMBIO_CONTRASENA = {'cambiar_mi_contrasena'}


def debe_cambiar_bloquea(vista):
    return session.get('debe_cambiar') and vista.__name__ not in RUTAS_SIN_CAMBIO_CONTRASENA


def requiere_login(vista):
    @wraps(vista)
    def envoltorio(*args, **kwargs):
        if not session.get('autenticado'):
            return jsonify({"error": "No autorizado"}), 401
        if debe_cambiar_bloquea(vista):
            return jsonify({"error": "Tienes que cambiar la contraseña", "debe_cambiar": True}), 403
        return vista(*args, **kwargs)
    return envoltorio


def requiere_admin(vista):
    @wraps(vista)
    def envoltorio(*args, **kwargs):
        if not session.get('autenticado'):
            return jsonify({"error": "No autorizado"}), 401
        if debe_cambiar_bloquea(vista):
            return jsonify({"error": "Tienes que cambiar la contraseña", "debe_cambiar": True}), 403
        if not session.get('es_admin'):
            return jsonify({"error": "Solo para administradores"}), 403
        return vista(*args, **kwargs)
    return envoltorio


# Límite de intentos de login fallidos por IP (contra quien prueba contraseñas)
MAX_FALLOS_LOGIN = 10
VENTANA_FALLOS_LOGIN = 15 * 60
fallos_login = defaultdict(deque)


def login_bloqueado(ip):
    ahora = time.time()
    fallos = fallos_login[ip]
    while fallos and ahora - fallos[0] > VENTANA_FALLOS_LOGIN:
        fallos.popleft()
    return len(fallos) >= MAX_FALLOS_LOGIN


def iniciar_sesion(usuario_id, nombre, es_admin, recordar, debe_cambiar=False):
    session.clear()
    session['autenticado'] = True
    session['usuario_id'] = usuario_id
    session['nombre'] = nombre
    session['es_admin'] = bool(es_admin)
    session['debe_cambiar'] = bool(debe_cambiar)
    session.permanent = bool(recordar)


# =======================================================
# SESIÓN DE LA INTRANET
# =======================================================

@app.route('/api/login', methods=['POST'])
def login():
    if not login_configurado():
        return jsonify({"error": "Login no configurado en el servidor"}), 503
    ip = request.remote_addr
    if login_bloqueado(ip):
        return jsonify({"error": "Demasiados intentos. Espera unos minutos"}), 429
    datos = request.get_json(silent=True) or {}
    usuario = str(datos.get('usuario', '')).strip()
    password = str(datos.get('password', ''))
    recordar = datos.get('recordar')

    # 1) Administrador definido en el servidor (backend.env)
    if ADMIN_USER and ADMIN_PASSWORD_HASH and hmac.compare_digest(usuario, ADMIN_USER) \
            and check_password_hash(ADMIN_PASSWORD_HASH, password):
        iniciar_sesion(None, ADMIN_USER, True, recordar)
        return jsonify(datos_sesion())

    # 2) Usuarios personales creados desde la intranet
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM usuarios WHERE usuario = ? AND activo = 1', (usuario,)).fetchone()
    conexion.close()
    if fila and check_password_hash(fila['password_hash'], password):
        iniciar_sesion(fila['id'], fila['nombre'], fila['es_admin'], recordar, fila['debe_cambiar'])
        return jsonify(datos_sesion())

    fallos_login[ip].append(time.time())
    return jsonify({"error": "Usuario o contraseña incorrectos"}), 401


@app.route('/api/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({"autenticado": False})


def datos_sesion():
    if not session.get('autenticado'):
        return {"autenticado": False}
    return {
        "autenticado": True,
        "usuario_id": session.get('usuario_id'),
        "nombre": session.get('nombre') or ADMIN_USER,
        "es_admin": bool(session.get('es_admin', True)),
        "debe_cambiar": bool(session.get('debe_cambiar')),
    }


@app.route('/api/sesion', methods=['GET'])
def estado_sesion():
    return jsonify(datos_sesion())


# =======================================================
# FORMULARIO DE CONTACTO
# =======================================================

CONTACTO_DESTINO = os.environ.get('SIO_CONTACTO_DESTINO', 'sio@icm.csic.es')
PATRON_EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
MAX_ENVIOS_POR_HORA = 30  # per IP; darrere del proxy del CSIC tothom té la mateixa
envios_por_ip = defaultdict(deque)


def demasiados_envios(ip):
    ahora = time.time()
    envios = envios_por_ip[ip]
    while envios and ahora - envios[0] > 3600:
        envios.popleft()
    if len(envios) >= MAX_ENVIOS_POR_HORA:
        return True
    envios.append(ahora)
    return False


def enviar_correo(mensaje):
    host = os.environ['SIO_SMTP_HOST']
    puerto = int(os.environ.get('SIO_SMTP_PORT', '25'))
    with smtplib.SMTP(host, puerto, timeout=15) as smtp:
        if os.environ.get('SIO_SMTP_STARTTLS') == '1':
            smtp.starttls()
        if os.environ.get('SIO_SMTP_USER'):
            smtp.login(os.environ['SIO_SMTP_USER'], os.environ.get('SIO_SMTP_PASSWORD', ''))
        smtp.send_message(mensaje)


@app.route('/api/contacto', methods=['POST'])
def contacto():
    datos = request.get_json(silent=True) or {}

    # Campo trampa: los humanos no lo ven, los bots lo rellenan
    if datos.get('web'):
        return jsonify({"mensaje": "Consulta enviada"}), 200

    nombre = str(datos.get('nombre', '')).strip()
    email = str(datos.get('email', '')).strip()
    texto = str(datos.get('mensaje', '')).strip()

    if not nombre or not texto or not PATRON_EMAIL.match(email):
        return jsonify({"error": "Revisa el nombre, el email y el mensaje"}), 400
    if len(nombre) > 200 or len(email) > 254 or len(texto) > 5000 or '\n' in nombre or '\r' in nombre:
        return jsonify({"error": "Algún campo es demasiado largo"}), 400

    if demasiados_envios(request.remote_addr):
        return jsonify({"error": "Demasiadas consultas. Inténtalo más tarde"}), 429
    # Es desa a la intranet (Sol·licituds web), encara que el correu no surti
    id_solicitud = guardar_solicitud({'tipo': 'contacto', 'nombre': nombre, 'email': email, 'idioma': str(datos.get('idioma', ''))[:5],
                                      'asunto': f'Consulta desde la web del SIO: {nombre}', 'cuerpo': texto})
    if not os.environ.get('SIO_SMTP_HOST'):
        return jsonify({"mensaje": "Consulta enviada"}), 200

    mensaje = EmailMessage()
    mensaje['Subject'] = f'Consulta desde la web del SIO: {nombre}'
    mensaje['From'] = os.environ.get('SIO_SMTP_FROM', CONTACTO_DESTINO)
    mensaje['To'] = CONTACTO_DESTINO
    mensaje['Reply-To'] = email
    mensaje.set_content(f'Nombre: {nombre}\nEmail: {email}\n\n{texto}\n\n'
                        f'Gestiónala en la intranet: {WEB_PUBLICA}/intranet?solicitud={id_solicitud}\n')

    try:
        enviar_correo(mensaje)
    except Exception as e:
        print("Error enviando consulta (queda guardada en la intranet):", e)
    return jsonify({"mensaje": "Consulta enviada"}), 200


# =======================================================
# SOLICITUDES DE SERVICIOS (Pelagia, tanque, instrumentos...)
# =======================================================
# La web prepara el asunto y el texto en el idioma del usuario y el servidor los
# envía a sio@icm.csic.es con Reply-To del solicitante: así no hace falta abrir
# el programa de correo de quien la pide.

TIPOS_SOLICITUD = {'pelagia', 'tanque', 'instrumento', 'salinidad', 'fondeo', 'prototipado', 'idi'}
EXTENSIONES_ADJUNTO = {
    '.pdf': ('application', 'pdf'),
    '.doc': ('application', 'msword'),
    '.docx': ('application', 'vnd.openxmlformats-officedocument.wordprocessingml.document'),
    '.odt': ('application', 'vnd.oasis.opendocument.text'),
}
MAX_ADJUNTO = 10 * 1024 * 1024
MAX_SOLICITUDES_POR_HORA = 60  # per IP; darrere del proxy del CSIC tothom té la mateixa
solicitudes_por_ip = defaultdict(deque)


def demasiadas_solicitudes(ip):
    ahora = time.time()
    envios = solicitudes_por_ip[ip]
    while envios and ahora - envios[0] > 3600:
        envios.popleft()
    if len(envios) >= MAX_SOLICITUDES_POR_HORA:
        return True
    envios.append(ahora)
    return False


def registrar_no_enviada(datos, motivo, estado='nova', adjunto=None):
    """Una sol·licitud que no ha pogut entrar (document sense signar, massa sol·licituds, camp trampa...)
    es desa igualment a la intranet amb el motiu, perquè el SIO en sàpiga res i pugui contactar."""
    tipo = datos.get('tipo', '').strip()
    nombre = datos.get('nombre', '').strip()[:200]
    email = datos.get('email', '').strip()[:254]
    if tipo not in TIPOS_SOLICITUD or not nombre or not PATRON_EMAIL.match(email):
        print(f"Sol·licitud no desada ({motivo}): tipus={tipo!r} nom={nombre!r}")
        return
    try:
        nombre_adjunto = os.path.basename((adjunto.filename or '').replace('\\', '/'))[:150] if adjunto else ''
        contenido = None
        if adjunto and adjunto.filename and os.path.splitext(adjunto.filename)[1].lower() in EXTENSIONES_ADJUNTO:
            adjunto.seek(0)
            contenido = adjunto.read(MAX_ADJUNTO + 1)
            if len(contenido) > MAX_ADJUNTO:
                contenido = None
        try:
            instrumento_id = int(datos.get('instrumento_id') or 0) or None
        except ValueError:
            instrumento_id = None
        id_sol = guardar_solicitud({
            'tipo': tipo, 'nombre': nombre, 'email': email, 'institucion': datos.get('institucion', '').strip()[:200],
            'idioma': datos.get('idioma', '')[:5], 'asunto': f"[Web SIO] {datos.get('asunto', '').strip()[:250]}",
            'cuerpo': datos.get('cuerpo', '').strip()[:10000],
            'dias': [d.strip() for d in datos.get('dias', '').split(',') if fecha_valida(d.strip())][:200],
            'instrumento_id': instrumento_id, 'adjunto_contenido': contenido, 'firmado': False,
            'adjunto_nombre': nombre_adjunto if contenido is not None else ''})
        conexion = conectar_bd()
        conexion.execute('UPDATE solicitudes SET estado = ?, notas = ? WHERE id = ?',
                         (estado, f"⚠️ No ha entrat bé des de la web: {motivo}. A la persona li ha sortit un error "
                                  f"(potser ho ha tornat a provar). Contacteu-hi si cal.", id_sol))
        conexion.commit()
        conexion.close()
        print(f"Sol·licitud {id_sol} desada amb avís: {motivo}")
    except Exception as e:
        print("No s'ha pogut desar la sol·licitud no enviada:", e)


@app.route('/api/solicitud', methods=['POST'])
def solicitud():
    datos = request.form

    # Campo trampa: los humanos no lo ven, los bots lo rellenan (però de vegades l'emplena
    # l'autocompletar del navegador: es desa tancada, per si de cas era una persona)
    if datos.get('web'):
        registrar_no_enviada(datos, "s'ha omplert el camp amagat antirobots (pot ser un robot o l'autocompletar del navegador)",
                             estado='tancada', adjunto=request.files.get('adjunto'))
        return jsonify({"mensaje": "Solicitud enviada"}), 200

    tipo = datos.get('tipo', '').strip()
    nombre = datos.get('nombre', '').strip()
    email = datos.get('email', '').strip()
    asunto = datos.get('asunto', '').strip()
    cuerpo = datos.get('cuerpo', '').strip()

    if tipo not in TIPOS_SOLICITUD or not nombre or not asunto or not cuerpo or not PATRON_EMAIL.match(email):
        return jsonify({"error": "Revisa el nombre, el email y los datos de la solicitud"}), 400
    if (len(nombre) > 200 or len(email) > 254 or len(asunto) > 250 or len(cuerpo) > 10000
            or any(c in campo for campo in (nombre, email, asunto) for c in '\r\n')):
        return jsonify({"error": "Algún campo es demasiado largo"}), 400

    adjunto = request.files.get('adjunto')
    contenido_adjunto = None
    if adjunto and adjunto.filename:
        extension = os.path.splitext(adjunto.filename)[1].lower()
        if extension not in EXTENSIONES_ADJUNTO:
            registrar_no_enviada(datos, f"l'adjunt no és PDF ni Word ({extension or 'sense extensió'})")
            return jsonify({"error": "El archivo adjunto debe ser PDF o Word"}), 415
        contenido_adjunto = adjunto.read(MAX_ADJUNTO + 1)
        if len(contenido_adjunto) > MAX_ADJUNTO:
            registrar_no_enviada(datos, "l'adjunt ocupa més de 10 MB")
            return jsonify({"error": "El archivo adjunto ocupa más de 10 MB"}), 413
    elif tipo == 'pelagia':
        registrar_no_enviada(datos, "falta el Pla de campanya")
        return jsonify({"error": "Falta el Plan de Campaña"}), 400
    elif tipo == 'instrumento':
        registrar_no_enviada(datos, "falta el document de préstec signat")
        return jsonify({"error": "Falta el documento de préstamo firmado"}), 400

    # Dades estructurades (per gestionar-la a la intranet i passar els dies al calendari)
    institucion = datos.get('institucion', '').strip()[:200]
    dias = [d.strip() for d in datos.get('dias', '').split(',') if fecha_valida(d.strip())][:200]
    try:
        instrumento_id = int(datos.get('instrumento_id') or 0) or None
    except ValueError:
        instrumento_id = None
    firmado = False
    if tipo == 'instrumento':
        # El document de préstec ha de tornar signat digitalment (AutoFirma, Adobe amb certificat...)
        if not adjunto.filename.lower().endswith('.pdf'):
            registrar_no_enviada(datos, "el document de préstec no és un PDF", adjunto=adjunto)
            return jsonify({"error": "El documento de préstamo debe ser un PDF firmado digitalmente"}), 415
        firmado = pdf_firmado(contenido_adjunto)
        if not firmado:
            registrar_no_enviada(datos, "el document de préstec no porta signatura digital (s'adjunta el que ha pujat)", adjunto=adjunto)
            return jsonify({"error": "El documento de préstamo no está firmado digitalmente"}), 422

    if demasiadas_solicitudes(request.remote_addr):
        registrar_no_enviada(datos, "massa sol·licituds en una hora des de la mateixa adreça", adjunto=adjunto)
        return jsonify({"error": "Demasiadas solicitudes. Inténtalo más tarde"}), 429
    id_solicitud = guardar_solicitud({
        'tipo': tipo, 'nombre': nombre, 'email': email, 'institucion': institucion, 'idioma': datos.get('idioma', '')[:5],
        'asunto': f'[Web SIO] {asunto}', 'cuerpo': cuerpo, 'dias': dias, 'instrumento_id': instrumento_id,
        'adjunto_contenido': contenido_adjunto, 'firmado': firmado,
        'adjunto_nombre': os.path.basename(adjunto.filename.replace('\\', '/'))[:150] if contenido_adjunto is not None else ''})
    if not os.environ.get('SIO_SMTP_HOST'):
        return jsonify({"mensaje": "Solicitud enviada"}), 200

    mensaje = EmailMessage()
    mensaje['Subject'] = f'[Web SIO] {asunto}'
    mensaje['From'] = os.environ.get('SIO_SMTP_FROM', CONTACTO_DESTINO)
    mensaje['To'] = CONTACTO_DESTINO
    mensaje['Reply-To'] = email
    enlace = f'{WEB_PUBLICA}/intranet?solicitud={id_solicitud}'
    recurso = RECURSO_DE_SOLICITUD.get(tipo)
    resumen, ocupados, instrumento = '', [], ''
    if recurso and dias:
        conexion = conectar_bd()
        ocupados = dias_ocupados(conexion, recurso, instrumento_id, dias)
        if instrumento_id:
            i = conexion.execute('SELECT nombre, numero_serie FROM instrumentos WHERE id = ?', (instrumento_id,)).fetchone()
            instrumento = (i['nombre'] + (f" ({i['numero_serie']})" if i['numero_serie'] else '')) if i else ''
        conexion.close()
        resumen = texto_tramos(dias)
    texto = (f'Solicitud enviada desde la web del SIO.\n'
             f'Nombre: {nombre}\nEmail: {email}\n'
             + (f'Instrumento: {instrumento}\n' if instrumento else '')
             + (f'Días: {resumen} ({len(set(dias))} días)\n' if resumen else '')
             + ('Documento de préstamo: firmado digitalmente ✔\n' if firmado else '')
             + (f"⚠️ Ya hay reservas estos días: {texto_tramos(ocupados)}\n" if ocupados else '')
             + (f'\n✅ ACEPTAR Y RESERVAR LOS DÍAS (un clic en la intranet): {enlace}&acceptar=1\n' if resumen else '')
             + f'\n(Para contestar, responde a este correo: va a {email}.)\n'
             f'Gestiónala en la intranet (responder, pasarla al calendario): {enlace}\n\n'
             f'----------------------------------------\n\n{cuerpo}\n')
    mensaje.set_content(texto)
    if resumen:
        filas = ''.join(f'<tr><td style="padding:2px 12px 2px 0;color:#555">{esc_html(k)}</td><td><strong>{esc_html(v)}</strong></td></tr>'
                        for k, v in (('Nombre', f'{nombre}' + (f' ({institucion})' if institucion else '')), ('Email', email),
                                     ('Instrumento', instrumento), ('Días', f'{resumen} ({len(set(dias))} días)'),
                                     ('Documento', 'firmado digitalmente ✔' if firmado else '')) if v)
        aviso = (f'<p style="background:#fff4e5;color:#7a4300;padding:8px 12px;border-left:3px solid #f0a640">'
                 f'⚠️ Ya hay reservas estos días: <strong>{esc_html(texto_tramos(ocupados))}</strong></p>') if ocupados else ''
        mensaje.add_alternative(
            f'<div style="font-family:Arial,sans-serif;font-size:14px;color:#222">'
            f'<p>Solicitud enviada desde la web del SIO.</p><table>{filas}</table>{aviso}'
            f'<p style="margin:18px 0"><a href="{esc_html(enlace)}&amp;acceptar=1" style="background:#1e7e34;color:#fff;'
            f'padding:12px 22px;border-radius:6px;text-decoration:none;font-weight:bold;display:inline-block">'
            f'✅ Aceptar y reservar los días</a></p>'
            f'<p style="color:#666;font-size:12px">Se abre la intranet: un clic y los días quedan reservados en el calendario. '
            f'Para contestar, responde a este correo (va a {esc_html(email)}). '
            f'<a href="{esc_html(enlace)}">Ver la solicitud</a></p>'
            f'<hr><pre style="white-space:pre-wrap;font-family:inherit">{esc_html(cuerpo)}</pre></div>', subtype='html')
    if contenido_adjunto is not None:
        tipo_mime, subtipo = EXTENSIONES_ADJUNTO[os.path.splitext(adjunto.filename)[1].lower()]
        nombre_archivo = os.path.basename(adjunto.filename.replace('\\', '/'))[:150] or 'adjunto'
        mensaje.add_attachment(contenido_adjunto, maintype=tipo_mime, subtype=subtipo, filename=nombre_archivo)

    try:
        enviar_correo(mensaje)
    except Exception as e:
        print("Error enviando solicitud (queda guardada en la intranet):", e)
    return jsonify({"mensaje": "Solicitud enviada"}), 200


# La base de datos se busca junto a este archivo, no en la carpeta desde la que se arranca
DB_PATH = os.environ.get('SIO_DB_PATH', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sio_inventario.db'))


# Función para conectarnos a la base de datos
def conectar_bd():
    conexion = sqlite3.connect(DB_PATH)
    conexion.row_factory = sqlite3.Row 
    return conexion

# Instruments que van junts (p. ex. la gàbia del CTD amb els seus sensors): cada
# component té grupo_id = l'instrument principal. Es mostren, es presten i es
# reserven tots junts a través del principal.
def crear_columna_grupo_instrumentos():
    conexion = conectar_bd()
    if conexion.execute("SELECT 1 FROM sqlite_master WHERE name = 'instrumentos'").fetchone():
        columnas = [f['name'] for f in conexion.execute('PRAGMA table_info(instrumentos)')]
        if 'grupo_id' not in columnas:
            try:
                conexion.execute('ALTER TABLE instrumentos ADD COLUMN grupo_id INTEGER REFERENCES instrumentos(id)')
                conexion.commit()
            except sqlite3.OperationalError:
                pass  # l'altre procés de gunicorn l'ha afegit alhora
    conexion.close()


crear_columna_grupo_instrumentos()


def familia_instrumento(conexion, instrumento_id):
    """Ids de l'instrument principal i de tots els seus components."""
    fila = conexion.execute('SELECT id, grupo_id FROM instrumentos WHERE id = ?', (instrumento_id,)).fetchone()
    if not fila:
        return {instrumento_id}
    principal = fila['grupo_id'] or fila['id']
    return {principal} | {f['id'] for f in conexion.execute(
        'SELECT id FROM instrumentos WHERE grupo_id = ?', (principal,))}


def validar_grupo(conexion, datos, id_actual=None):
    """grupo_id vàlid (o None): ha d'existir, no ser ell mateix ni un altre component,
    i un instrument que ja té components no pot passar a ser-ne un."""
    valor = datos.get('grupo_id')
    if valor in (None, '', 0, '0'):
        return None, None
    try:
        grupo_id = int(valor)
    except (TypeError, ValueError):
        return None, "Grupo no válido"
    fila = conexion.execute('SELECT id, grupo_id FROM instrumentos WHERE id = ?', (grupo_id,)).fetchone()
    if not fila or grupo_id == id_actual or fila['grupo_id']:
        return None, "Grupo no válido"
    if id_actual and conexion.execute('SELECT 1 FROM instrumentos WHERE grupo_id = ?', (id_actual,)).fetchone():
        return None, "Este instrumento ya tiene componentes"
    return grupo_id, None


# Ruta principal: GET para leer, POST para escribir
@app.route('/api/instrumentos', methods=['GET', 'POST'])
def gestionar_instrumentos():
    
    # Si la web pide LEER los instrumentos
    if request.method == 'GET':
        try:
            conexion = conectar_bd()
            instrumentos = conexion.execute('SELECT * FROM instrumentos').fetchall()
            # Si avui està prestat o reservat al calendari d'equip, fins quan (sense noms)
            hoy = date.today().isoformat()
            prestados = {f['instrumento_id']: f['hasta'] for f in conexion.execute(
                "SELECT instrumento_id, MAX(fin) AS hasta FROM reservas WHERE recurso = 'instrument' "
                "AND inicio <= ? AND fin >= ? GROUP BY instrumento_id", (hoy, hoy))}
            conexion.close()
            # Si es presta la gàbia (o algun component), està en préstec tot el grup
            principal = {f['id']: f['grupo_id'] or f['id'] for f in instrumentos}
            por_grupo = {}
            for iid, hasta in prestados.items():
                g = principal.get(iid, iid)
                por_grupo[g] = max(por_grupo.get(g, hasta), hasta)
            lista_instrumentos = [dict(fila, prestado_hasta=por_grupo.get(principal[fila['id']]))
                                  for fila in instrumentos]
            return jsonify(lista_instrumentos)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # Si la web pide GUARDAR un instrumento nuevo
    if request.method == 'POST':
        if not session.get('autenticado'):
            return jsonify({"error": "No autorizado"}), 401
        try:
            nuevo_equipo = request.json
            conexion = conectar_bd()
            grupo_id, error = validar_grupo(conexion, nuevo_equipo)
            conexion.close()
            if error:
                return jsonify({"error": error}), 400
            
            conexion = conectar_bd()
            cursor = conexion.cursor()
            
            cursor.execute('''
                INSERT INTO instrumentos 
                (categoria, subcategoria, nombre, marca, estado, ultima_calibracion, descripcion, parametros_tecnicos, numero_serie, grupo_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                nuevo_equipo.get('categoria', 'Física'),
                nuevo_equipo.get('subcategoria', 'General'),
                nuevo_equipo.get('nombre', 'Sense Nom'),
                nuevo_equipo.get('marca', ''),
                nuevo_equipo.get('estado', 'Disponible'),
                nuevo_equipo.get('ultima_calibracion', ''),
                nuevo_equipo.get('descripcion', ''),
                nuevo_equipo.get('parametros_tecnicos', ''),
                nuevo_equipo.get('numero_serie', ''),
                grupo_id
            ))
            
            conexion.commit()
            conexion.close()
            
            return jsonify({"mensaje": "Equip desat correctament al SIO!"}), 201
            
        except Exception as e:
            return jsonify({"error": str(e)}), 500


# Ruta para modificar: PUT para editar, DELETE para borrar
@app.route('/api/instrumentos/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_instrumento(id):

    # Si la web pide ELIMINAR
    if request.method == 'DELETE':
        conn = conectar_bd()
        cursor = conn.cursor()
        cursor.execute('UPDATE instrumentos SET grupo_id = NULL WHERE grupo_id = ?', (id,))
        cursor.execute('DELETE FROM instrumentos WHERE id = ?', (id,))
        conn.commit()
        conn.close()
        return '', 204

    # Si la web pide ACTUALIZAR / EDITAR
    if request.method == 'PUT':
        try:
            datos = request.json
            conn = conectar_bd()
            grupo_id, error = validar_grupo(conn, datos, id)
            if error:
                conn.close()
                return jsonify({"error": error}), 400
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE instrumentos 
                SET nombre = ?, marca = ?, categoria = ?, subcategoria = ?, 
                    ultima_calibracion = ?, descripcion = ?, parametros_tecnicos = ?, numero_serie = ?, grupo_id = ?
                WHERE id = ?
            ''', (
                datos.get('nombre'), 
                datos.get('marca'), 
                datos.get('categoria'), 
                datos.get('subcategoria'), 
                datos.get('ultima_calibracion'), 
                datos.get('descripcion'), 
                datos.get('parametros_tecnicos'),
                datos.get('numero_serie'), 
                grupo_id,
                id
            ))
            
            conn.commit()
            conn.close()
            return jsonify({'mensaje': 'Instrumento actualizado correctamente'}), 200
        except Exception as e:
            return jsonify({"error": str(e)}), 500
# =======================================================
# RUTAS PARA PROYECTOS (Añadido con las nuevas descripciones y PIT)
# =======================================================

# Columnes afegides als projectes:
#  - imagen: foto de portada opcional a la pàgina pública (ruta de la web, p. ex. /tortuga.webp)
#  - descripcion_corta/ampliada en castellà (_es) i anglès (_en); les columnes sense sufix són el català
#    (el text principal). Si falta una traducció, la web mostra el castellà o el català.
TEXTOS_TRADUCIDOS = ('descripcion_corta_es', 'descripcion_ampliada_es', 'descripcion_corta_en', 'descripcion_ampliada_en')


def crear_columnas_proyectos():
    conexion = conectar_bd()
    columnas = [fila['name'] for fila in conexion.execute('PRAGMA table_info(proyectos)')]
    for columna in ('imagen', 'nextcloud') + TEXTOS_TRADUCIDOS:
        if columnas and columna not in columnas:
            try:
                conexion.execute(f"ALTER TABLE proyectos ADD COLUMN {columna} TEXT NOT NULL DEFAULT ''")
                conexion.commit()
            except sqlite3.OperationalError:
                pass  # l'altre procés de gunicorn l'ha afegida alhora
    conexion.close()


def extras_proyecto(conexion, datos, id=None):
    """Imatge i traduccions. En editar, el que el formulari no envia (pantalla antiga) es manté."""
    anterior = conexion.execute('SELECT * FROM proyectos WHERE id = ?', (id,)).fetchone() if id else None
    def valor(clave, limpiar=lambda v: str(v or '')):
        if clave in datos:
            return limpiar(datos[clave])
        return anterior[clave] if anterior is not None else ''
    return (valor('imagen', imagen_proyecto),) + tuple(valor(c) for c in TEXTOS_TRADUCIDOS) + (valor('nextcloud', enlace_nextcloud),)


def enlace_nextcloud(valor):
    """Enllaç a la carpeta del projecte al Nextcloud (SACO): només adreces https; només el veu el personal."""
    valor = str(valor or '').strip()
    return valor if valor.startswith('https://') and len(valor) <= 500 and not any(c in valor for c in '"\'<> ') else ''


crear_columnas_proyectos()


def imagen_proyecto(valor):
    """Només rutes de la pròpia web (/...) o adreces https; si no, cap imatge."""
    valor = str(valor or '').strip()
    if len(valor) > 300 or '..' in valor or any(c in valor for c in '"\'<> '):
        return ''
    if (valor.startswith('/') and not valor.startswith('//')) or valor.startswith('https://'):
        return valor
    return ''


@app.route('/api/proyectos', methods=['GET', 'POST'])
def gestionar_proyectos():
    
    # LEER proyectos
    if request.method == 'GET':
        try:
            conexion = conectar_bd()
            proyectos = conexion.execute('SELECT * FROM proyectos').fetchall()
            conexion.close()
            # L'enllaç al Nextcloud (carpeta compartida) només per al personal amb sessió
            privados = () if session.get('autenticado') else ('nextcloud',)
            return jsonify([{k: v for k, v in dict(fila).items() if k not in privados} for fila in proyectos])
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # GUARDAR nuevo proyecto
    if request.method == 'POST':
        if not session.get('autenticado'):
            return jsonify({"error": "No autorizado"}), 401
        try:
            datos = request.json
            conexion = conectar_bd()
            cursor = conexion.cursor()
            
            # AÑADIDO: pit en el INSERT
            cursor.execute('''
                INSERT INTO proyectos 
                (titulo, categoria, estado, descripcion_corta, descripcion_ampliada, investigador_principal, pit, imagen,
                 descripcion_corta_es, descripcion_ampliada_es, descripcion_corta_en, descripcion_ampliada_en, nextcloud)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                titulo_proyecto(datos.get('titulo')),
                datos.get('categoria', ''),
                datos.get('estado', ''),
                datos.get('descripcion_corta', ''),
                datos.get('descripcion_ampliada', ''),
                datos.get('investigador_principal', ''),
                datos.get('pit', ''), # <-- Aquí recogemos el PIT
            ) + extras_proyecto(conexion, datos))
            
            conexion.commit()
            conexion.close()
            return jsonify({"mensaje": "Projecte registrat correctament"}), 201
            
        except Exception as e:
            print("Error en POST:", e)
            return jsonify({"error": str(e)}), 500


@app.route('/api/proyectos/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_proyecto(id):

    # ELIMINAR proyecto
    if request.method == 'DELETE':
        conn = conectar_bd()
        cursor = conn.cursor()
        cursor.execute('DELETE FROM proyectos WHERE id = ?', (id,))
        conn.commit()
        conn.close()
        return '', 204

    # EDITAR proyecto
    if request.method == 'PUT':
        try:
            datos = request.json
            conn = conectar_bd()
            cursor = conn.cursor()
            
            # AÑADIDO: pit = ? en el UPDATE
            cursor.execute('''
                UPDATE proyectos 
                SET titulo = ?, categoria = ?, estado = ?, 
                    descripcion_corta = ?, descripcion_ampliada = ?, investigador_principal = ?, pit = ?, imagen = ?,
                    descripcion_corta_es = ?, descripcion_ampliada_es = ?, descripcion_corta_en = ?, descripcion_ampliada_en = ?,
                    nextcloud = ?
                WHERE id = ?
            ''', (
                titulo_proyecto(datos.get('titulo')),
                datos.get('categoria'), 
                datos.get('estado'), 
                datos.get('descripcion_corta'), 
                datos.get('descripcion_ampliada'), 
                datos.get('investigador_principal'),
                datos.get('pit'), # <-- Aquí recogemos el PIT
            ) + extras_proyecto(conn, datos, id) + (id,))
            
            conn.commit()
            conn.close()
            return jsonify({'mensaje': 'Projecte actualitzat correctament'}), 200
        except Exception as e:
            print("Error en PUT:", e)
            return jsonify({"error": str(e)}), 500


# =======================================================
# USUARIOS Y DIARIO DE ACTIVIDAD
# =======================================================

TIPOS_NOTA = ['campanya', 'servei', 'desenvolupament', 'manteniment', 'calibratge',
              'divulgacio', 'formacio', 'reunio', 'gestio', 'altres']
VISIBILIDADES = ['interna', 'publica']
# Temps dedicat a una nota: intervals d'hores (el mateix a src/utils/diario.js)
INTERVALOS_HORAS = {'0-1': (0, 1), '1-3': (1, 3), '3-5': (3, 5), '5-8': (5, 8), '8+': (8, 16)}
PATRON_FECHA = re.compile(r'^\d{4}-\d{2}-\d{2}$')
PATRON_USUARIO = re.compile(r'^[a-z0-9._-]{3,30}$')
FOTOS_DIR = os.environ.get('SIO_FOTOS_DIR', os.path.join(os.path.dirname(DB_PATH), 'fotos'))
MAX_FOTOS_POR_NOTA = 12
LADO_FOTO, LADO_MINIATURA = 1600, 480


def titulo_proyecto(titulo):
    """Nom d'un projecte: sempre en majúscules (amb accents: «Càmeres» → «CÀMERES»)."""
    return str(titulo or '').strip().upper()


def crear_tablas():
    """Crea las tablas nuevas si no existen (la base de datos ya está en uso)."""
    conexion = conectar_bd()
    conexion.executescript("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario TEXT NOT NULL UNIQUE,
            nombre TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            es_admin INTEGER NOT NULL DEFAULT 0,
            activo INTEGER NOT NULL DEFAULT 1,
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS notas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT NOT NULL,
            usuario_id INTEGER REFERENCES usuarios(id),
            autor TEXT NOT NULL,
            proyecto_id INTEGER REFERENCES proyectos(id),
            tipo TEXT NOT NULL DEFAULT 'altres',
            titulo TEXT NOT NULL,
            texto TEXT NOT NULL DEFAULT '',
            visibilidad TEXT NOT NULL DEFAULT 'interna',
            creado TEXT NOT NULL DEFAULT (datetime('now')),
            actualizado TEXT
        );
        CREATE INDEX IF NOT EXISTS notas_fecha ON notas(fecha);
        CREATE TABLE IF NOT EXISTS fotos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nota_id INTEGER NOT NULL REFERENCES notas(id),
            archivo TEXT NOT NULL,
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS fotos_nota ON fotos(nota_id);
    """)
    # Columnas añadidas después (fase 2): aprobación de las notas públicas
    columnas = [fila['name'] for fila in conexion.execute('PRAGMA table_info(notas)')]
    if 'publicada' not in columnas:
        conexion.execute('ALTER TABLE notas ADD COLUMN publicada INTEGER NOT NULL DEFAULT 0')
    if 'publicada_por' not in columnas:
        conexion.execute('ALTER TABLE notas ADD COLUMN publicada_por TEXT')
    # Temps dedicat (interval d'hores) i per a qui és la feina (p. ex. Comunicació)
    # Qui hi ha participat, a més de qui l'escriu: llista JSON de noms, o ["*"] = tot l'equip
    for columna in ('horas', 'para', 'participantes'):
        if columna not in columnas:
            try:
                conexion.execute(f'ALTER TABLE notas ADD COLUMN {columna} TEXT')
            except sqlite3.OperationalError:
                pass  # l'altre procés de gunicorn l'ha afegit alhora
    # Usuarios que tienen que cambiar la contraseña al entrar
    columnas = [fila['name'] for fila in conexion.execute('PRAGMA table_info(usuarios)')]
    if 'debe_cambiar' not in columnas:
        conexion.execute('ALTER TABLE usuarios ADD COLUMN debe_cambiar INTEGER NOT NULL DEFAULT 0')
    # Els noms dels projectes, sempre en majúscules (també els que ja hi havia)
    if conexion.execute("SELECT 1 FROM sqlite_master WHERE name = 'proyectos'").fetchone():
        for pid, titulo in conexion.execute('SELECT id, titulo FROM proyectos').fetchall():
            if titulo and titulo != titulo_proyecto(titulo):
                conexion.execute('UPDATE proyectos SET titulo = ? WHERE id = ?', (titulo_proyecto(titulo), pid))
    conexion.commit()
    conexion.close()
    os.makedirs(FOTOS_DIR, exist_ok=True)


crear_tablas()


def validar_nota(datos):
    """Devuelve (valores, error). proyecto_id puede ser None (nota sin proyecto)."""
    fecha = str(datos.get('fecha', '')).strip()
    titulo = str(datos.get('titulo', '')).strip()
    texto = str(datos.get('texto', '') or '')
    tipo = datos.get('tipo') or 'altres'
    visibilidad = datos.get('visibilidad') or 'interna'
    proyecto_id = datos.get('proyecto_id')

    if not PATRON_FECHA.match(fecha):
        return None, "Fecha no válida (AAAA-MM-DD)"
    if not titulo or len(titulo) > 200:
        return None, "El título es obligatorio (máximo 200 caracteres)"
    if len(texto) > 100000:
        return None, "El texto es demasiado largo"
    if tipo not in TIPOS_NOTA:
        return None, "Tipo no válido"
    if visibilidad not in VISIBILIDADES:
        return None, "Visibilidad no válida"
    if proyecto_id in ('', None):
        proyecto_id = None
    else:
        try:
            proyecto_id = int(proyecto_id)
        except (TypeError, ValueError):
            return None, "Proyecto no válido"
        conexion = conectar_bd()
        existe = conexion.execute('SELECT 1 FROM proyectos WHERE id = ?', (proyecto_id,)).fetchone()
        conexion.close()
        if not existe:
            return None, "El proyecto no existe"
    return (fecha, titulo, texto, tipo, visibilidad, proyecto_id), None


def extras_nota(datos):
    """Temps dedicat, «per a» i participants (opcionals). Retorna ((horas, para, participantes), error)."""
    horas = datos.get('horas') or None
    para = str(datos.get('para') or '').strip() or None
    if horas is not None and horas not in INTERVALOS_HORAS:
        return None, "Tiempo dedicado no válido"
    if para is not None and len(para) > 100:
        return None, "«Para» es demasiado largo (máximo 100 caracteres)"
    participantes = datos.get('participantes') or []
    if not isinstance(participantes, list) or len(participantes) > 60:
        return None, "Persona no válida"
    noms = []
    for p in participantes:
        p = str(p or '').strip()[:100]
        if p and p not in noms:
            noms.append(p)
    if '*' in noms:
        noms = ['*']   # tot l'equip
    return (horas, para, json_lib.dumps(noms, ensure_ascii=False) if noms else None), None


def participantes_nota(nota):
    try:
        return json_lib.loads(nota.get('participantes') or '[]')
    except ValueError:
        return []


def puede_editar(nota):
    if session.get('es_admin'):
        return True
    return nota['usuario_id'] is not None and nota['usuario_id'] == session.get('usuario_id')


@app.route('/api/notas', methods=['GET', 'POST'])
@requiere_login
def gestionar_notas():
    if request.method == 'GET':
        condiciones, valores = [], []
        if request.args.get('desde'):
            condiciones.append('n.fecha >= ?')
            valores.append(request.args['desde'])
        if request.args.get('hasta'):
            condiciones.append('n.fecha <= ?')
            valores.append(request.args['hasta'])
        proyecto = request.args.get('proyecto')
        if proyecto == 'ninguno':
            condiciones.append('n.proyecto_id IS NULL')
        elif proyecto:
            condiciones.append('n.proyecto_id = ?')
            valores.append(proyecto)
        if request.args.get('tipo'):
            condiciones.append('n.tipo = ?')
            valores.append(request.args['tipo'])
        if request.args.get('autor'):
            condiciones.append("(n.autor = ? OR n.participantes LIKE ? OR n.participantes = '[\"*\"]')")
            valores += [request.args['autor'], '%' + json_lib.dumps(request.args['autor'], ensure_ascii=False) + '%']
        donde = ('WHERE ' + ' AND '.join(condiciones)) if condiciones else ''
        conexion = conectar_bd()
        filas = conexion.execute(
            'SELECT n.*, p.titulo AS proyecto_titulo '
            'FROM notas n LEFT JOIN proyectos p ON p.id = n.proyecto_id '
            f'{donde} ORDER BY n.fecha DESC, n.id DESC', valores).fetchall()
        notas = con_fotos(conexion, [dict(f) for f in filas])
        conexion.close()
        for n in notas:
            n['participantes'] = participantes_nota(n)
        return jsonify(notas)

    datos = request.get_json(silent=True) or {}
    valores, error = validar_nota(datos)
    if not error:
        extras, error = extras_nota(datos)
    if error:
        return jsonify({"error": error}), 400
    conexion = conectar_bd()
    cursor = conexion.execute(
        'INSERT INTO notas (fecha, titulo, texto, tipo, visibilidad, proyecto_id, horas, para, participantes, usuario_id, autor) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        valores + extras + (session.get('usuario_id'), session.get('nombre') or ADMIN_USER))
    conexion.commit()
    nuevo_id = cursor.lastrowid
    conexion.close()
    return jsonify({"id": nuevo_id}), 201


@app.route('/api/notas/personas')
@requiere_login
def personas_notas():
    """Gent que es pot afegir com a participant d'una nota (usuaris actius)."""
    conexion = conectar_bd()
    filas = conexion.execute('SELECT id, nombre, plantilla FROM usuarios WHERE activo = 1 ORDER BY nombre').fetchall()
    conexion.close()
    return jsonify([dict(f) for f in filas])


@app.route('/api/notas/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_nota(id):
    conexion = conectar_bd()
    nota = conexion.execute('SELECT * FROM notas WHERE id = ?', (id,)).fetchone()
    if not nota:
        conexion.close()
        return jsonify({"error": "La nota no existe"}), 404
    if not puede_editar(nota):
        conexion.close()
        return jsonify({"error": "Solo puede modificarla quien la escribió o un administrador"}), 403

    if request.method == 'DELETE':
        for foto in conexion.execute('SELECT archivo FROM fotos WHERE nota_id = ?', (id,)).fetchall():
            borrar_archivos_foto(foto['archivo'])
        conexion.execute('DELETE FROM fotos WHERE nota_id = ?', (id,))
        conexion.execute('DELETE FROM notas WHERE id = ?', (id,))
        conexion.commit()
        conexion.close()
        return '', 204

    datos = request.get_json(silent=True) or {}
    valores, error = validar_nota(datos)
    if not error:
        extras, error = extras_nota(datos)
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    # Si la nota deja de ser pública, o la cambia alguien que no es administrador,
    # deja de estar publicada y tiene que volver a aprobarse
    publicada = nota['publicada'] and valores[4] == 'publica' and session.get('es_admin')
    conexion.execute(
        'UPDATE notas SET fecha = ?, titulo = ?, texto = ?, tipo = ?, visibilidad = ?, proyecto_id = ?, '
        "horas = ?, para = ?, participantes = ?, publicada = ?, actualizado = datetime('now') WHERE id = ?",
        valores + extras + (1 if publicada else 0, id))
    conexion.commit()
    conexion.close()
    return jsonify({"id": id})


def con_fotos(conexion, notas):
    """Añade a cada nota la lista de ids de sus fotos."""
    if not notas:
        return notas
    ids = [n['id'] for n in notas]
    marcas = ','.join('?' * len(ids))
    por_nota = defaultdict(list)
    for f in conexion.execute(f'SELECT id, nota_id FROM fotos WHERE nota_id IN ({marcas}) ORDER BY id', ids):
        por_nota[f['nota_id']].append(f['id'])
    for n in notas:
        n['fotos'] = por_nota.get(n['id'], [])
    return notas


def borrar_archivos_foto(archivo):
    for nombre in (archivo, 'mini-' + archivo):
        try:
            os.remove(os.path.join(FOTOS_DIR, nombre))
        except FileNotFoundError:
            pass


def guardar_foto(fichero):
    """Reduce la foto, la gira según el EXIF y la guarda en WebP (y una miniatura). Devuelve el nombre."""
    try:
        imagen = Image.open(fichero.stream)
        imagen.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return None
    imagen = ImageOps.exif_transpose(imagen)
    if imagen.mode not in ('RGB', 'RGBA'):
        imagen = imagen.convert('RGB')
    nombre = uuid.uuid4().hex + '.webp'
    grande = imagen.copy()
    grande.thumbnail((LADO_FOTO, LADO_FOTO))
    grande.save(os.path.join(FOTOS_DIR, nombre), 'WEBP', quality=80, method=4)
    imagen.thumbnail((LADO_MINIATURA, LADO_MINIATURA))
    imagen.save(os.path.join(FOTOS_DIR, 'mini-' + nombre), 'WEBP', quality=75, method=4)
    return nombre


@app.route('/api/notas/<int:id>/fotos', methods=['POST'])
@requiere_login
def subir_fotos(id):
    conexion = conectar_bd()
    nota = conexion.execute('SELECT * FROM notas WHERE id = ?', (id,)).fetchone()
    if not nota:
        conexion.close()
        return jsonify({"error": "La nota no existe"}), 404
    if not puede_editar(nota):
        conexion.close()
        return jsonify({"error": "Solo puede añadir fotos quien escribió la nota o un administrador"}), 403
    ficheros = request.files.getlist('fotos')
    ya = conexion.execute('SELECT COUNT(*) FROM fotos WHERE nota_id = ?', (id,)).fetchone()[0]
    if not ficheros:
        conexion.close()
        return jsonify({"error": "No se ha recibido ninguna foto"}), 400
    if ya + len(ficheros) > MAX_FOTOS_POR_NOTA:
        conexion.close()
        return jsonify({"error": f"Máximo {MAX_FOTOS_POR_NOTA} fotos por nota"}), 400
    rechazadas = []
    for fichero in ficheros:
        nombre = guardar_foto(fichero)
        if nombre:
            conexion.execute('INSERT INTO fotos (nota_id, archivo) VALUES (?, ?)', (id, nombre))
        else:
            rechazadas.append(fichero.filename)
    conexion.commit()
    conexion.close()
    return jsonify({"rechazadas": rechazadas}), 201


@app.route('/api/fotos/<int:id>', methods=['GET', 'DELETE'])
def foto(id):
    conexion = conectar_bd()
    fila = conexion.execute(
        'SELECT f.archivo, n.* FROM fotos f JOIN notas n ON n.id = f.nota_id WHERE f.id = ?', (id,)).fetchone()
    conexion.close()
    if not fila:
        return jsonify({"error": "No existe"}), 404
    archivo = fila['archivo']

    if request.method == 'DELETE':
        if not session.get('autenticado'):
            return jsonify({"error": "No autorizado"}), 401
        if not puede_editar(fila):
            return jsonify({"error": "No puedes borrar esta foto"}), 403
        conexion = conectar_bd()
        conexion.execute('DELETE FROM fotos WHERE id = ?', (id,))
        conexion.commit()
        conexion.close()
        borrar_archivos_foto(archivo)
        return '', 204

    # Las fotos de notas aprobadas para la web las ve cualquiera; el resto, solo el equipo
    es_publica = fila['visibilidad'] == 'publica' and fila['publicada']
    if not es_publica and not session.get('autenticado'):
        return jsonify({"error": "No existe"}), 404
    nombre = ('mini-' + archivo) if request.args.get('mini') else archivo
    respuesta = send_from_directory(FOTOS_DIR, nombre, mimetype='image/webp', max_age=3600)
    if not es_publica:
        respuesta.headers['Cache-Control'] = 'private, max-age=3600'
    return respuesta


@app.route('/api/notas/<int:id>/publicacion', methods=['PUT'])
@requiere_admin
def publicar_nota(id):
    publicar = bool((request.get_json(silent=True) or {}).get('publicada'))
    conexion = conectar_bd()
    nota = conexion.execute('SELECT visibilidad FROM notas WHERE id = ?', (id,)).fetchone()
    if not nota:
        conexion.close()
        return jsonify({"error": "La nota no existe"}), 404
    if publicar and nota['visibilidad'] != 'publica':
        conexion.close()
        return jsonify({"error": "Solo se pueden publicar las notas marcadas como públicas"}), 400
    conexion.execute('UPDATE notas SET publicada = ?, publicada_por = ? WHERE id = ?',
                     (1 if publicar else 0, session.get('nombre') if publicar else None, id))
    conexion.commit()
    conexion.close()
    return jsonify({"id": id, "publicada": publicar})


@app.route('/api/diario', methods=['GET'])
def diario_publico():
    """Notas aprobadas para la web (sin login): el diario de campaña público."""
    try:
        limite = min(int(request.args.get('limite', 200)), 200)
    except ValueError:
        limite = 200
    conexion = conectar_bd()
    filas = conexion.execute(
        'SELECT n.id, n.fecha, n.titulo, n.texto, n.tipo, n.autor, n.proyecto_id, p.titulo AS proyecto_titulo '
        'FROM notas n LEFT JOIN proyectos p ON p.id = n.proyecto_id '
        "WHERE n.visibilidad = 'publica' AND n.publicada = 1 "
        'ORDER BY n.fecha DESC, n.id DESC LIMIT ?', (limite,)).fetchall()
    notas = con_fotos(conexion, [dict(f) for f in filas])
    conexion.close()
    return jsonify(notas)


@app.route('/api/usuarios', methods=['GET', 'POST'])
@requiere_admin
def gestionar_usuarios():
    conexion = conectar_bd()
    if request.method == 'GET':
        filas = conexion.execute(
            'SELECT id, usuario, nombre, email, es_admin, activo, debe_cambiar, plantilla, creado FROM usuarios ORDER BY nombre').fetchall()
        conexion.close()
        return jsonify([dict(f) for f in filas])

    datos = request.get_json(silent=True) or {}
    usuario = str(datos.get('usuario', '')).strip().lower()
    nombre = str(datos.get('nombre', '')).strip()
    password = str(datos.get('password', ''))
    error = None
    if not PATRON_USUARIO.match(usuario):
        error = "Usuario: de 3 a 30 letras minúsculas, números, punto, guion o guion bajo"
    elif usuario == (ADMIN_USER or '').lower():
        error = "Ese nombre de usuario está reservado"
    elif not nombre or len(nombre) > 100:
        error = "El nombre es obligatorio"
    elif len(password) < 8:
        error = "La contraseña debe tener al menos 8 caracteres"
    email = None
    if not error:
        email, error = validar_email_usuario(conexion, datos.get('email'))
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    try:
        conexion.execute(
            'INSERT INTO usuarios (usuario, nombre, email, password_hash, es_admin, debe_cambiar) VALUES (?, ?, ?, ?, ?, 1)',
            (usuario, nombre, email, generate_password_hash(password), 1 if datos.get('es_admin') else 0))
        conexion.commit()
    except sqlite3.IntegrityError:
        conexion.close()
        return jsonify({"error": "Ese usuario ya existe"}), 400
    conexion.close()
    return jsonify({"usuario": usuario}), 201


@app.route('/api/usuarios/<int:id>', methods=['PUT', 'DELETE'])
@requiere_admin
def modificar_usuario(id):
    if request.method == 'DELETE':
        if id == session.get('usuario_id'):
            return jsonify({"error": "No puedes borrar tu propio usuario"}), 400
        conexion = conectar_bd()
        if not conexion.execute('SELECT 1 FROM usuarios WHERE id = ?', (id,)).fetchone():
            conexion.close()
            return jsonify({"error": "El usuario no existe"}), 404
        notas = conexion.execute('SELECT COUNT(*) FROM notas WHERE usuario_id = ?', (id,)).fetchone()[0]
        if notas:
            conexion.close()
            return jsonify({"error": f"Tiene {notas} notas en el diario: no se puede borrar sin perderlas. Desactívalo."}), 400
        conexion.execute('DELETE FROM usuarios WHERE id = ?', (id,))
        conexion.commit()
        conexion.close()
        return '', 204

    datos = request.get_json(silent=True) or {}
    cambios, valores = [], []
    nombre_nuevo = None
    if 'usuario' in datos:
        usuario = str(datos['usuario']).strip().lower()
        if not PATRON_USUARIO.match(usuario):
            return jsonify({"error": "Usuario: de 3 a 30 letras minúsculas, números, punto, guion o guion bajo"}), 400
        if usuario == (ADMIN_USER or '').lower():
            return jsonify({"error": "Ese nombre de usuario está reservado"}), 400
        cambios.append('usuario = ?')
        valores.append(usuario)
    if 'nombre' in datos:
        nombre = str(datos['nombre']).strip()
        if not nombre:
            return jsonify({"error": "El nombre es obligatorio"}), 400
        cambios.append('nombre = ?')
        valores.append(nombre)
        nombre_nuevo = nombre
    if 'es_admin' in datos:
        cambios.append('es_admin = ?')
        valores.append(1 if datos['es_admin'] else 0)
    if 'activo' in datos:
        cambios.append('activo = ?')
        valores.append(1 if datos['activo'] else 0)
    if 'plantilla' in datos:
        cambios.append('plantilla = ?')
        valores.append(1 if datos['plantilla'] else 0)
    if datos.get('password'):
        if len(str(datos['password'])) < 8:
            return jsonify({"error": "La contraseña debe tener al menos 8 caracteres"}), 400
        cambios.append('password_hash = ?')
        valores.append(generate_password_hash(str(datos['password'])))
        cambios.append('debe_cambiar = 1')
    conexion = conectar_bd()
    if not conexion.execute('SELECT 1 FROM usuarios WHERE id = ?', (id,)).fetchone():
        conexion.close()
        return jsonify({"error": "El usuario no existe"}), 404
    if 'email' in datos:
        email, error = validar_email_usuario(conexion, datos['email'], id)
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        cambios.append('email = ?')
        valores.append(email)
    if cambios:
        try:
            conexion.execute(f'UPDATE usuarios SET {", ".join(cambios)} WHERE id = ?', valores + [id])
        except sqlite3.IntegrityError:
            conexion.close()
            return jsonify({"error": "Ese usuario ya existe"}), 400
        # El nombre del autor también se guarda en cada nota: se corrige en todas las suyas
        if nombre_nuevo:
            conexion.execute('UPDATE notas SET autor = ? WHERE usuario_id = ?', (nombre_nuevo, id))
        conexion.commit()
    conexion.close()
    if nombre_nuevo and id == session.get('usuario_id'):
        session['nombre'] = nombre_nuevo
    return jsonify({"id": id})


@app.route('/api/mi-contrasena', methods=['POST'])
@requiere_login
def cambiar_mi_contrasena():
    if session.get('usuario_id') is None:
        return jsonify({"error": "La contraseña del administrador del servidor se cambia en backend.env"}), 400
    datos = request.get_json(silent=True) or {}
    actual, nueva = str(datos.get('actual', '')), str(datos.get('nueva', ''))
    if len(nueva) < 8:
        return jsonify({"error": "La contraseña nueva debe tener al menos 8 caracteres"}), 400
    if nueva == actual:
        return jsonify({"error": "La contraseña nueva tiene que ser distinta de la actual"}), 400
    conexion = conectar_bd()
    fila = conexion.execute('SELECT password_hash FROM usuarios WHERE id = ?', (session['usuario_id'],)).fetchone()
    if not fila or not check_password_hash(fila['password_hash'], actual):
        conexion.close()
        return jsonify({"error": "La contraseña actual no es correcta"}), 400
    conexion.execute('UPDATE usuarios SET password_hash = ?, debe_cambiar = 0 WHERE id = ?',
                     (generate_password_hash(nueva), session['usuario_id']))
    conexion.commit()
    conexion.close()
    session['debe_cambiar'] = False
    return jsonify({"cambiada": True})


# ---------------------------------------------------------------------------
# Calendari d'equip: qui és al centre, reserves de recursos i avisos
# ---------------------------------------------------------------------------
# Tipus d'entrada del calendari. FUERA_DEL_CENTRO = la persona no és al centre
# (compta per a l'avís de falta de personal). AUSENCIAS_PATRON = el patró no pot
# sortir amb la Pelagia (una «campanya» pot ser la mateixa sortida, no avisa).
TIPOS_CALENDARIO = ['teletreball', 'campanya', 'servei', 'vacances', 'baixa', 'absencia', 'formacio', 'reunio', 'altres',
                    'disponibilitat']
# «disponibilitat»: nota de dates d'un projecte (quan et necessiten, possibles vacances...). No treu ningú del centre.
# Les entrades amb «privada» = 1 només les veu la persona de l'entrada (usuario_id) i no compten per als avisos.
# «servei»: persona ocupada en un servei (Pelagia, tancs, préstec...): compta com a no disponible
FUERA_DEL_CENTRO = {'teletreball', 'campanya', 'servei', 'vacances', 'baixa', 'formacio'}
# Per a l'avís de falta de personal també compta l'absència d'unes hores (metge, gestions...);
# per als altres avisos (reserves, compromisos que coincideixen) no.
FUERA_PARA_PERSONAL = FUERA_DEL_CENTRO | {'absencia'}
AUSENCIAS_PATRON = {'teletreball', 'vacances', 'baixa', 'formacio'}
RECURSOS = ['pelagia', 'tanc', 'instrument']
AJUSTES_INICIALES = {'minim_presents': '3', 'patro_pelagia': 'brian'}
MAX_DIAS_CONSULTA = 400

# Festius de Barcelona (Catalunya + els dos locals). Es poden afegir i treure
# des de la intranet; aquests només es carreguen la primera vegada.
FESTIUS_INICIALES = [
    ('2026-01-01', 'Any Nou'), ('2026-01-06', 'Reis'), ('2026-04-03', 'Divendres Sant'),
    ('2026-04-06', 'Dilluns de Pasqua'), ('2026-05-01', 'Festa del Treball'),
    ('2026-05-25', 'Segona Pasqua (local Barcelona)'), ('2026-06-24', 'Sant Joan'),
    ('2026-08-15', "L'Assumpció"), ('2026-09-11', 'Diada Nacional de Catalunya'),
    ('2026-09-24', 'La Mercè (local Barcelona)'), ('2026-10-12', "Festa Nacional d'Espanya"),
    ('2026-11-01', 'Tots Sants'), ('2026-12-08', 'La Immaculada'), ('2026-12-25', 'Nadal'),
    ('2026-12-26', 'Sant Esteve'),
    ('2027-01-01', 'Any Nou'), ('2027-01-06', 'Reis'), ('2027-03-26', 'Divendres Sant'),
    ('2027-03-29', 'Dilluns de Pasqua'), ('2027-05-01', 'Festa del Treball'),
    ('2027-05-17', 'Segona Pasqua (local Barcelona, pendent de confirmar)'), ('2027-06-24', 'Sant Joan'),
    ('2027-08-15', "L'Assumpció"), ('2027-09-11', 'Diada Nacional de Catalunya'),
    ('2027-09-24', 'La Mercè (local Barcelona, pendent de confirmar)'),
    ('2027-10-12', "Festa Nacional d'Espanya"), ('2027-11-01', 'Tots Sants'),
    ('2027-12-08', 'La Immaculada'), ('2027-12-25', 'Nadal'), ('2027-12-26', 'Sant Esteve'),
]


def crear_tablas_calendario():
    conexion = conectar_bd()
    conexion.executescript("""
        CREATE TABLE IF NOT EXISTS calendario (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER REFERENCES usuarios(id),  -- NULL = tot l'equip
            tipo TEXT NOT NULL,
            inicio TEXT NOT NULL,
            fin TEXT NOT NULL,
            nota TEXT NOT NULL DEFAULT '',
            creado_por INTEGER,
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS calendario_fechas ON calendario(inicio, fin);
        CREATE TABLE IF NOT EXISTS reservas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recurso TEXT NOT NULL,
            instrumento_id INTEGER REFERENCES instrumentos(id),
            inicio TEXT NOT NULL,
            fin TEXT NOT NULL,
            usuario_id INTEGER REFERENCES usuarios(id),
            para TEXT NOT NULL DEFAULT '',
            proposito TEXT NOT NULL DEFAULT '',
            creado_por INTEGER,
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS reservas_fechas ON reservas(inicio, fin);
        CREATE TABLE IF NOT EXISTS festius (
            fecha TEXT PRIMARY KEY,
            nombre TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ajustes (
            clave TEXT PRIMARY KEY,
            valor TEXT NOT NULL
        );
    """)
    columnas = [fila['name'] for fila in conexion.execute('PRAGMA table_info(usuarios)')]
    columnas_cal = [fila['name'] for fila in conexion.execute('PRAGMA table_info(calendario)')]
    if 'proyecto_id' not in columnas_cal:
        try:  # projecte de l'entrada (p. ex. la campanya de SALADET)
            conexion.execute('ALTER TABLE calendario ADD COLUMN proyecto_id INTEGER REFERENCES proyectos(id)')
        except sqlite3.OperationalError:
            pass
    if 'privada' not in columnas_cal:
        try:  # 1 = només la veu la persona de l'entrada
            conexion.execute('ALTER TABLE calendario ADD COLUMN privada INTEGER NOT NULL DEFAULT 0')
        except sqlite3.OperationalError:
            pass  # l'altre procés de gunicorn l'ha afegit alhora
    for columna in ('hora_inicio', 'hora_fin'):
        if columna not in columnas_cal:
            try:  # hora opcional (HH:MM), p. ex. una formació de 9:00 a 14:00; '' = tot el dia
                conexion.execute(f"ALTER TABLE calendario ADD COLUMN {columna} TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError:
                pass  # l'altre procés de gunicorn l'ha afegit alhora
    if 'plantilla' not in columnas:
        # 1 = compta per a l'avís de falta de personal
        try:
            conexion.execute('ALTER TABLE usuarios ADD COLUMN plantilla INTEGER NOT NULL DEFAULT 1')
        except sqlite3.OperationalError:
            pass  # l'altre procés de gunicorn l'ha afegit alhora
    for clave, valor in AJUSTES_INICIALES.items():
        conexion.execute('INSERT OR IGNORE INTO ajustes (clave, valor) VALUES (?, ?)', (clave, valor))
    if not conexion.execute("SELECT 1 FROM ajustes WHERE clave = 'festius_carregats'").fetchone():
        conexion.executemany('INSERT OR IGNORE INTO festius (fecha, nombre) VALUES (?, ?)', FESTIUS_INICIALES)
        conexion.execute("INSERT OR IGNORE INTO ajustes (clave, valor) VALUES ('festius_carregats', '1')")
    conexion.commit()
    conexion.close()


crear_tablas_calendario()


def leer_ajustes(conexion):
    ajustes = dict(AJUSTES_INICIALES)
    ajustes.update({f['clave']: f['valor'] for f in conexion.execute('SELECT clave, valor FROM ajustes')})
    return {'minim_presents': int(ajustes['minim_presents']), 'patro_pelagia': ajustes['patro_pelagia']}


def fecha_valida(texto):
    try:
        return date.fromisoformat(texto) if PATRON_FECHA.match(texto or '') else None
    except ValueError:
        return None


def hora_valida(texto):
    """'HH:MM' (00:00-23:59) o '' si no n'hi ha. None = no vàlida."""
    texto = str(texto or '').strip()
    if not texto:
        return ''
    try:
        hora, minuto = (int(x) for x in texto.split(':'))
    except ValueError:
        return None
    if not (0 <= hora <= 23 and 0 <= minuto <= 59) or len(texto.split(':')[1]) != 2:
        return None
    return f'{hora:02d}:{minuto:02d}'


def validar_rango(datos):
    """Comprova inici i fi (AAAA-MM-DD, fi >= inici). Retorna (inicio, fin, error)."""
    inicio = fecha_valida(str(datos.get('inicio', '')).strip())
    fin_texto = str(datos.get('fin') or datos.get('inicio') or '').strip()
    fin = fecha_valida(fin_texto)
    if not inicio or not fin:
        return None, None, "Fecha no válida (AAAA-MM-DD)"
    if fin < inicio:
        return None, None, "La fecha final es anterior a la inicial"
    if (fin - inicio).days > 366:
        return None, None, "El periodo no puede superar un año"
    return inicio.isoformat(), fin.isoformat(), None


def dias_entre(inicio, fin):
    dia, ultimo = date.fromisoformat(inicio), date.fromisoformat(fin)
    while dia <= ultimo:
        yield dia.isoformat()
        dia += timedelta(days=1)


def usuario_existe(conexion, usuario_id):
    return conexion.execute('SELECT 1 FROM usuarios WHERE id = ? AND activo = 1', (usuario_id,)).fetchone() is not None


def puede_editar_calendario(fila):
    """El calendari és de tot l'equip: qualsevol persona amb sessió pot editar qualsevol entrada o reserva."""
    return bool(session.get('autenticado'))


def calcular_avisos(conexion, desde, hasta):
    """Avisos del periode: falta de personal, recursos reservats dues vegades,
    Pelagia reservada quan el patró no hi és, una persona amb dos compromisos alhora,
    el responsable d'una reserva absent i instruments en manteniment reservats.
    Caps de setmana i festius no compten."""
    ajustes = leer_ajustes(conexion)
    festius = {f['fecha'] for f in conexion.execute(
        'SELECT fecha FROM festius WHERE fecha BETWEEN ? AND ?', (desde, hasta))}
    plantilla = {f['id']: f['nombre'] for f in conexion.execute(
        'SELECT id, nombre FROM usuarios WHERE activo = 1 AND plantilla = 1')}
    entradas = conexion.execute(
        '''SELECT c.id, c.usuario_id, c.tipo, c.inicio, c.fin, c.nota, c.hora_inicio, c.hora_fin,
                  u.nombre AS persona, p.titulo AS proyecto
           FROM calendario c LEFT JOIN usuarios u ON u.id = c.usuario_id LEFT JOIN proyectos p ON p.id = c.proyecto_id
           WHERE c.inicio <= ? AND c.fin >= ? AND c.privada = 0 ORDER BY c.inicio, c.id''',
        (hasta, desde)).fetchall()
    reservas = conexion.execute(
        '''SELECT r.*, i.nombre AS instrumento, i.estado AS estado_instrumento, u.nombre AS persona FROM reservas r
           LEFT JOIN instrumentos i ON i.id = r.instrumento_id LEFT JOIN usuarios u ON u.id = r.usuario_id
           WHERE r.inicio <= ? AND r.fin >= ? ORDER BY r.inicio, r.id''', (hasta, desde)).fetchall()
    patron = conexion.execute('SELECT id, nombre FROM usuarios WHERE usuario = ? AND activo = 1',
                              (ajustes['patro_pelagia'],)).fetchone()
    # Instrument principal de cada instrument (els components d'una gàbia van amb el principal)
    principal_de = {f['id']: f['grupo_id'] or f['id'] for f in conexion.execute('SELECT id, grupo_id FROM instrumentos')}

    def laborable(dia):
        return dia not in festius and date.fromisoformat(dia).weekday() < 5

    def fuera(usuario_id, dia, tipos):
        return any(e['usuario_id'] == usuario_id and e['tipo'] in tipos and e['inicio'] <= dia <= e['fin']
                   for e in entradas)

    avisos = []
    # 1. Falta de personal
    if plantilla:
        for dia in dias_entre(desde, hasta):
            if not laborable(dia):
                continue
            presentes = [u for u in plantilla if not fuera(u, dia, FUERA_PARA_PERSONAL)]
            if len(presentes) < ajustes['minim_presents']:
                avisos.append({'id': f'personal:{dia}', 'tipo': 'personal', 'fecha': dia,
                               'datos': {'presentes': len(presentes), 'total': len(plantilla)},
                               'texto': f"Només {len(presentes)} de {len(plantilla)} persones al centre"})

    # 2. El mateix recurs reservat dues vegades els mateixos dies
    for i, a in enumerate(reservas):
        for b in reservas[i + 1:]:
            if a['recurso'] != b['recurso'] or (a['recurso'] == 'instrument' and
                                                principal_de.get(a['instrumento_id'], a['instrumento_id']) !=
                                                principal_de.get(b['instrumento_id'], b['instrumento_id'])):
                continue
            inicio, fin = max(a['inicio'], b['inicio']), min(a['fin'], b['fin'])
            if inicio > fin:
                continue
            nombre = a['instrumento'] or 'instrument' if a['recurso'] == 'instrument' else NOMBRE_RECURSO[a['recurso']]
            avisos.append({'id': f"conflicte:{a['id']}-{b['id']}", 'tipo': 'conflicte',
                           'fecha': max(inicio, desde), 'fin': fin,
                           'datos': {'recurso': a['recurso'], 'instrumento': a['instrumento']},
                           'texto': f"{nombre}: dues reserves els mateixos dies"})

    # 3. Pelagia reservada sense el patró
    for r in reservas:
        if r['recurso'] != 'pelagia':
            continue
        if not patron:
            avisos.append({'id': f"patro:{r['id']}", 'tipo': 'patro', 'fecha': max(r['inicio'], desde), 'datos': {},
                           'texto': "Pelagia reservada: no hi ha cap patró configurat"})
            continue
        dias = [d for d in dias_entre(max(r['inicio'], desde), min(r['fin'], hasta))
                if fuera(patron['id'], d, AUSENCIAS_PATRON)]
        if dias:
            avisos.append({'id': f"patro:{r['id']}:{dias[0]}", 'tipo': 'patro', 'fecha': dias[0], 'fin': dias[-1],
                           'datos': {'persona': patron['nombre']},
                           'texto': f"Pelagia reservada però {patron['nombre']} (patró) no hi és"})
    # 4. Una persona amb dos compromisos fora del centre els mateixos dies
    #    (p. ex. una campanya i un congrés, o dues campanyes diferents)
    fuera_de = [e for e in entradas if e['usuario_id'] is not None and e['tipo'] in FUERA_DEL_CENTRO]
    for i, a in enumerate(fuera_de):
        for b in fuera_de[i + 1:]:
            if a['usuario_id'] != b['usuario_id']:
                continue
            if a['tipo'] == b['tipo'] and (a['nota'] or '').strip().lower() == (b['nota'] or '').strip().lower():
                continue  # la mateixa cosa apuntada dues vegades
            inicio, fin = max(a['inicio'], b['inicio'], desde), min(a['fin'], b['fin'], hasta)
            if inicio > fin:
                continue
            que = lambda e: ETIQUETAS_CALENDARIO[e['tipo']] + ''.join(f" ({x})" for x in (e['nota'], e['proyecto']) if x)
            datos_e = lambda e: {'tipo': e['tipo'], 'nota': e['nota'], 'proyecto': e['proyecto']}
            avisos.append({'id': f"persona:{a['id']}-{b['id']}", 'tipo': 'persona', 'fecha': inicio, 'fin': fin,
                           'datos': {'persona': a['persona'], 'a': datos_e(a), 'b': datos_e(b)},
                           'texto': f"{a['persona']}: {que(a)} i {que(b)} coincideixen"})

    # (El responsable d'una reserva no cal que hi sigui: és qui en sap més del préstec, no qui
    #  fa servir el recurs. Per això no hi ha avís si està de vacances, campanya, etc.)

    # 6. Instrument reservat que està en manteniment o reparació
    for r in reservas:
        estado = (r['estado_instrumento'] or '').lower()
        if r['recurso'] == 'instrument' and ('manten' in estado or 'repar' in estado):
            avisos.append({'id': f"estat:{r['id']}", 'tipo': 'estat', 'fecha': max(r['inicio'], desde), 'fin': min(r['fin'], hasta),
                           'datos': {'instrumento': r['instrumento'], 'estado': r['estado_instrumento']},
                           'texto': f"{r['instrumento']}: reservat però està en «{r['estado_instrumento']}»"})

    avisos.sort(key=lambda a: (a['fecha'], a['tipo']))
    return avisos


ETIQUETAS_CALENDARIO = {'teletreball': 'teletreball', 'campanya': 'campanya', 'servei': 'servei', 'vacances': 'vacances',
                        'baixa': 'baixa', 'absencia': 'absència', 'formacio': 'formació', 'reunio': 'reunió', 'altres': 'altres',
                        'disponibilitat': 'disponibilitat'}
NOMBRE_RECURSO = {'pelagia': 'Pelagia', 'tanc': 'Tanc de proves', 'instrument': 'Instrument'}


@app.route('/api/calendario', methods=['GET'])
@requiere_login
def ver_calendario():
    desde = fecha_valida(request.args.get('desde', ''))
    hasta = fecha_valida(request.args.get('hasta', ''))
    if not desde or not hasta or hasta < desde or (hasta - desde).days > MAX_DIAS_CONSULTA:
        return jsonify({"error": "Periodo no válido"}), 400
    desde, hasta = desde.isoformat(), hasta.isoformat()
    conexion = conectar_bd()
    entradas = conexion.execute(
        '''SELECT c.*, u.nombre AS persona, p.titulo AS proyecto FROM calendario c
           LEFT JOIN usuarios u ON u.id = c.usuario_id LEFT JOIN proyectos p ON p.id = c.proyecto_id
           WHERE c.inicio <= ? AND c.fin >= ? AND (c.privada = 0 OR c.usuario_id = ?)
           ORDER BY c.inicio, c.id''', (hasta, desde, session.get('usuario_id'))).fetchall()
    reservas = conexion.execute(
        '''SELECT r.*, u.nombre AS persona, i.nombre AS instrumento, uc.nombre AS creador FROM reservas r
           LEFT JOIN usuarios u ON u.id = r.usuario_id LEFT JOIN instrumentos i ON i.id = r.instrumento_id
           LEFT JOIN usuarios uc ON uc.id = r.creado_por
           WHERE r.inicio <= ? AND r.fin >= ? ORDER BY r.inicio, r.id''', (hasta, desde)).fetchall()
    festius = conexion.execute(
        'SELECT fecha, nombre FROM festius WHERE fecha BETWEEN ? AND ? ORDER BY fecha', (desde, hasta)).fetchall()
    equipo = conexion.execute(
        'SELECT id, usuario, nombre, plantilla FROM usuarios WHERE activo = 1 ORDER BY nombre').fetchall()
    respuesta = {
        'entradas': [dict(e, editable=puede_editar_calendario(e)) for e in entradas],
        'reservas': [dict(r, editable=puede_editar_calendario(r)) for r in reservas],
        'festius': [dict(f) for f in festius],
        'equipo': [dict(u) for u in equipo],
        'ajustes': leer_ajustes(conexion),
        'avisos': calcular_avisos(conexion, desde, hasta),
    }
    conexion.close()
    return jsonify(respuesta)


def validar_entrada(conexion, datos):
    tipo = datos.get('tipo')
    if tipo not in TIPOS_CALENDARIO:
        return None, "Tipo no válido"
    inicio, fin, error = validar_rango(datos)
    if error:
        return None, error
    nota = str(datos.get('nota', '') or '').strip()
    if len(nota) > 500:
        return None, "La nota es demasiado larga (máximo 500 caracteres)"
    hora_inicio, hora_fin = hora_valida(datos.get('hora_inicio')), hora_valida(datos.get('hora_fin'))
    if hora_inicio is None or hora_fin is None:
        return None, "Hora no válida (HH:MM)"
    if hora_fin and not hora_inicio:
        return None, "Pon también la hora de inicio"
    if hora_fin and inicio == fin and hora_fin <= hora_inicio:
        return None, "La hora final es anterior a la inicial"
    privada = 1 if datos.get('privada') else 0
    usuario_id = datos.get('usuario_id', session.get('usuario_id'))
    if privada:
        usuario_id = session.get('usuario_id')  # una entrada privada sempre és teva
    if usuario_id in ('', None):
        # Entrada per a tot l'equip: només reunions i altres (no treu ningú del centre)
        if tipo not in ('reunio', 'altres'):
            return None, "Elige la persona"
        usuario_id = None
    else:
        try:
            usuario_id = int(usuario_id)
        except (TypeError, ValueError):
            return None, "Persona no válida"
        if not usuario_existe(conexion, usuario_id):
            return None, "La persona no existe"
    proyecto_id = datos.get('proyecto_id')
    if proyecto_id in ('', None):
        proyecto_id = None
    else:
        try:
            proyecto_id = int(proyecto_id)
        except (TypeError, ValueError):
            return None, "Proyecto no válido"
        if not conexion.execute('SELECT 1 FROM proyectos WHERE id = ?', (proyecto_id,)).fetchone():
            return None, "El proyecto no existe"
    return (usuario_id, tipo, inicio, fin, nota, proyecto_id, hora_inicio, hora_fin, privada), None


def entradas_altres_persones(conexion, datos, ja):
    """La mateixa entrada per a les altres persones triades («altres_usuarios»): una entrada per persona,
    perquè cadascuna compti al calendari (presents, falta de personal...). Retorna (llista de valors, error)."""
    altres = datos.get('altres_usuarios') or []
    if datos.get('privada'):
        return [], None  # una entrada privada és només teva: no es copia a ningú
    if not isinstance(altres, list) or len(altres) > 50:
        return None, "Persona no válida"
    resultat, vistos = [], set(ja)
    for u in altres:
        if u in ('', None):
            continue
        valores, error = validar_entrada(conexion, {**datos, 'usuario_id': u})
        if error:
            return None, error
        if valores[0] in vistos:
            continue
        vistos.add(valores[0])
        # Si ja té aquesta mateixa entrada (mateix tipus, dies i hora), no la dupliquem
        if conexion.execute('SELECT 1 FROM calendario WHERE usuario_id = ? AND tipo = ? AND inicio = ? AND fin = ?'
                            " AND COALESCE(hora_inicio, '') = COALESCE(?, '')",
                            (valores[0], valores[1], valores[2], valores[3], valores[6])).fetchone():
            continue
        resultat.append(valores)
    return resultat, None


def insertar_entrada(conexion, valores):
    return conexion.execute(
        'INSERT INTO calendario (usuario_id, tipo, inicio, fin, nota, proyecto_id, hora_inicio, hora_fin, privada, creado_por)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        valores + (session.get('usuario_id'),)).lastrowid


@app.route('/api/calendario/entradas', methods=['POST'])
@requiere_login
def crear_entrada_calendario():
    conexion = conectar_bd()
    datos = request.get_json(silent=True) or {}
    valores, error = validar_entrada(conexion, datos)
    altres = []
    if not error:
        altres, error = entradas_altres_persones(conexion, datos, {valores[0]})
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    ids = [insertar_entrada(conexion, v) for v in [valores] + altres]
    conexion.commit()
    conexion.close()
    return jsonify({"id": ids[0], "ids": ids}), 201


@app.route('/api/calendario/entradas/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_entrada_calendario(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM calendario WHERE id = ?', (id,)).fetchone()
    # Una entrada privada d'una altra persona és com si no existís
    if not fila or (fila['privada'] and fila['usuario_id'] != session.get('usuario_id')):
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if not puede_editar_calendario(fila):
        conexion.close()
        return jsonify({"error": "Solo puedes cambiar tus propias entradas"}), 403
    if request.method == 'DELETE':
        conexion.execute('DELETE FROM calendario WHERE id = ?', (id,))
    else:
        datos = request.get_json(silent=True) or {}
        datos.setdefault('usuario_id', fila['usuario_id'])
        datos.setdefault('proyecto_id', fila['proyecto_id'])
        datos.setdefault('hora_inicio', fila['hora_inicio'])
        datos.setdefault('hora_fin', fila['hora_fin'])
        datos.setdefault('privada', fila['privada'])
        valores, error = validar_entrada(conexion, datos)
        altres = []
        if not error:
            # En editar també es pot afegir gent: rep una còpia de l'entrada
            altres, error = entradas_altres_persones(conexion, datos, {valores[0]})
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        conexion.execute('UPDATE calendario SET usuario_id = ?, tipo = ?, inicio = ?, fin = ?, nota = ?, proyecto_id = ?,'
                         ' hora_inicio = ?, hora_fin = ?, privada = ? WHERE id = ?',
                         valores + (id,))
        for v in altres:
            insertar_entrada(conexion, v)
    conexion.commit()
    conexion.close()
    return ('', 204) if request.method == 'DELETE' else jsonify({"id": id})


def validar_reserva(conexion, datos):
    recurso = datos.get('recurso')
    if recurso not in RECURSOS:
        return None, "Recurso no válido"
    instrumento_id = None
    if recurso == 'instrument':
        try:
            instrumento_id = int(datos.get('instrumento_id'))
        except (TypeError, ValueError):
            return None, "Elige el instrumento"
        if not conexion.execute('SELECT 1 FROM instrumentos WHERE id = ?', (instrumento_id,)).fetchone():
            return None, "El instrumento no existe"
    inicio, fin, error = validar_rango(datos)
    if error:
        return None, error
    para = str(datos.get('para', '') or '').strip()
    proposito = str(datos.get('proposito', '') or '').strip()
    if len(para) > 200 or len(proposito) > 500:
        return None, "Texto demasiado largo"
    usuario_id = datos.get('usuario_id', session.get('usuario_id'))
    if usuario_id in ('', None):
        usuario_id = None
    else:
        try:
            usuario_id = int(usuario_id)
        except (TypeError, ValueError):
            return None, "Persona no válida"
        if not usuario_existe(conexion, usuario_id):
            return None, "La persona no existe"
    if not para:
        # Qui fa la reserva: si no s'escriu, qui l'apunta
        para = nombre_sesion()
    if not para:
        return None, "Indica quién hace la reserva"
    return (recurso, instrumento_id, inicio, fin, usuario_id, para, proposito), None


@app.route('/api/calendario/reservas', methods=['POST'])
@requiere_login
def crear_reserva():
    conexion = conectar_bd()
    valores, error = validar_reserva(conexion, request.get_json(silent=True) or {})
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    cursor = conexion.execute(
        '''INSERT INTO reservas (recurso, instrumento_id, inicio, fin, usuario_id, para, proposito, creado_por)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)''', valores + (session.get('usuario_id'),))
    conexion.commit()
    conexion.close()
    return jsonify({"id": cursor.lastrowid}), 201


@app.route('/api/calendario/reservas/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_reserva(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM reservas WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if not puede_editar_calendario(fila):
        conexion.close()
        return jsonify({"error": "Solo puedes cambiar tus propias reservas"}), 403
    if request.method == 'DELETE':
        conexion.execute('DELETE FROM reservas WHERE id = ?', (id,))
    else:
        datos = request.get_json(silent=True) or {}
        datos.setdefault('usuario_id', fila['usuario_id'])
        valores, error = validar_reserva(conexion, datos)
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        conexion.execute(
            '''UPDATE reservas SET recurso = ?, instrumento_id = ?, inicio = ?, fin = ?, usuario_id = ?,
               para = ?, proposito = ? WHERE id = ?''', valores + (id,))
    conexion.commit()
    conexion.close()
    return ('', 204) if request.method == 'DELETE' else jsonify({"id": id})


@app.route('/api/calendario/festius', methods=['GET', 'POST'])
@requiere_login
def gestionar_festius():
    conexion = conectar_bd()
    if request.method == 'GET':
        filas = conexion.execute('SELECT fecha, nombre FROM festius ORDER BY fecha').fetchall()
        conexion.close()
        return jsonify([dict(f) for f in filas])
    if not session.get('es_admin'):
        conexion.close()
        return jsonify({"error": "Solo administradores"}), 403
    datos = request.get_json(silent=True) or {}
    fecha = fecha_valida(str(datos.get('fecha', '')).strip())
    nombre = str(datos.get('nombre', '')).strip()
    if not fecha or not nombre or len(nombre) > 100:
        conexion.close()
        return jsonify({"error": "Indica la fecha y el nombre del festivo"}), 400
    conexion.execute('INSERT OR REPLACE INTO festius (fecha, nombre) VALUES (?, ?)', (fecha.isoformat(), nombre))
    conexion.commit()
    conexion.close()
    return jsonify({"fecha": fecha.isoformat()}), 201


@app.route('/api/calendario/festius/<fecha>', methods=['DELETE'])
@requiere_admin
def borrar_festiu(fecha):
    conexion = conectar_bd()
    conexion.execute('DELETE FROM festius WHERE fecha = ?', (fecha,))
    conexion.commit()
    conexion.close()
    return '', 204


@app.route('/api/calendario/ajustes', methods=['PUT'])
@requiere_admin
def cambiar_ajustes_calendario():
    datos = request.get_json(silent=True) or {}
    conexion = conectar_bd()
    if 'minim_presents' in datos:
        try:
            minimo = int(datos['minim_presents'])
        except (TypeError, ValueError):
            minimo = -1
        if not 0 <= minimo <= 50:
            conexion.close()
            return jsonify({"error": "Número de personas no válido"}), 400
        conexion.execute("INSERT OR REPLACE INTO ajustes (clave, valor) VALUES ('minim_presents', ?)", (str(minimo),))
    if 'patro_pelagia' in datos:
        patron = str(datos['patro_pelagia'] or '').strip().lower()
        if patron and not conexion.execute('SELECT 1 FROM usuarios WHERE usuario = ?', (patron,)).fetchone():
            conexion.close()
            return jsonify({"error": "Ese usuario no existe"}), 400
        conexion.execute("INSERT OR REPLACE INTO ajustes (clave, valor) VALUES ('patro_pelagia', ?)", (patron,))
    conexion.commit()
    ajustes = leer_ajustes(conexion)
    conexion.close()
    return jsonify(ajustes)


@app.route('/api/ocupacion', methods=['GET'])
def ocupacion_publica():
    """Dies ocupats d'un recurs per als calendaris públics (sense noms ni motius)."""
    recurso = request.args.get('recurso')
    if recurso not in RECURSOS:
        return jsonify({"error": "Recurso no válido"}), 400
    hoy = date.today()
    desde = fecha_valida(request.args.get('desde', '')) or hoy.replace(day=1)
    hasta = fecha_valida(request.args.get('hasta', '')) or desde + timedelta(days=MAX_DIAS_CONSULTA)
    if hasta < desde or (hasta - desde).days > MAX_DIAS_CONSULTA:
        return jsonify({"error": "Periodo no válido"}), 400
    desde, hasta = desde.isoformat(), hasta.isoformat()
    condiciones, valores = ['recurso = ?', 'inicio <= ?', 'fin >= ?'], [recurso, hasta, desde]
    conexion = conectar_bd()
    if recurso == 'instrument':
        try:
            familia = sorted(familia_instrumento(conexion, int(request.args.get('instrumento_id'))))
        except (TypeError, ValueError):
            conexion.close()
            return jsonify({"error": "Instrumento no válido"}), 400
        valores += familia
        condiciones.append(f"instrumento_id IN ({','.join('?' * len(familia))})")
    filas = conexion.execute(f'SELECT inicio, fin FROM reservas WHERE {" AND ".join(condiciones)}', valores).fetchall()
    conexion.close()
    dias = sorted({d for f in filas for d in dias_entre(max(f['inicio'], desde), min(f['fin'], hasta))})
    return jsonify(dias)


# ---------------------------------------------------------------------------
# Correu de cada usuari i «He oblidat la contrasenya»
# ---------------------------------------------------------------------------
# L'enllaç porta un testimoni signat amb SIO_SECRET_KEY que caduca en una hora
# i que deixa de valer quan es canvia la contrasenya (inclou un tros del hash).
# L'adreça de la web es fixa (SIO_URL_PUBLICA) perquè ningú pugui fer arribar
# un enllaç que apunti a una altra web canviant la capçalera Host.
URL_PUBLICA = os.environ.get('SIO_URL_PUBLICA', 'https://sio.icm.csic.es').rstrip('/')
VALIDEZ_ENLACE = 3600
MAX_RECUPERACIONES_POR_HORA = 5
recuperaciones_por_ip = defaultdict(deque)


def crear_columna_email():
    conexion = conectar_bd()
    columnas = [fila['name'] for fila in conexion.execute('PRAGMA table_info(usuarios)')]
    if 'email' not in columnas:
        try:
            conexion.execute('ALTER TABLE usuarios ADD COLUMN email TEXT')
        except sqlite3.OperationalError:
            pass  # l'altre procés de gunicorn l'ha afegit alhora
    conexion.commit()
    conexion.close()


crear_columna_email()


def validar_email_usuario(conexion, email, usuario_id=None):
    """Retorna (email normalitzat o None, error)."""
    email = str(email or '').strip().lower()
    if not email:
        return None, None
    if len(email) > 254 or not PATRON_EMAIL.match(email):
        return None, "Correo no válido"
    otro = conexion.execute('SELECT id FROM usuarios WHERE lower(email) = ? AND id IS NOT ?', (email, usuario_id)).fetchone()
    if otro:
        return None, "Ese correo ya lo tiene otro usuario"
    return email, None


def serializador_enlaces():
    return URLSafeTimedSerializer(app.config['SECRET_KEY'], salt='restablir-contrasenya')


def demasiadas_recuperaciones(ip):
    ahora = time.time()
    peticiones = recuperaciones_por_ip[ip]
    while peticiones and ahora - peticiones[0] > 3600:
        peticiones.popleft()
    if len(peticiones) >= MAX_RECUPERACIONES_POR_HORA:
        return True
    peticiones.append(ahora)
    return False


@app.route('/api/recuperar', methods=['POST'])
def recuperar_contrasena():
    # Sempre la mateixa resposta: no es diu si l'usuari o el correu existeixen
    respuesta = jsonify({"mensaje": "Si existe, te hemos enviado un enlace"})
    if not login_configurado() or not os.environ.get('SIO_SMTP_HOST'):
        return jsonify({"error": "El envío de correo no está configurado"}), 503
    if demasiadas_recuperaciones(request.remote_addr):
        return jsonify({"error": "Demasiadas peticiones. Inténtalo más tarde"}), 429
    dato = str((request.get_json(silent=True) or {}).get('usuario', '')).strip().lower()
    if not dato or len(dato) > 254:
        return respuesta
    conexion = conectar_bd()
    fila = conexion.execute(
        'SELECT id, nombre, usuario, email, password_hash FROM usuarios WHERE activo = 1 AND (usuario = ? OR lower(email) = ?)',
        (dato, dato)).fetchone()
    conexion.close()
    if not fila or not fila['email']:
        return respuesta
    testimonio = serializador_enlaces().dumps({'id': fila['id'], 'h': fila['password_hash'][-12:]})
    enlace = f"{URL_PUBLICA}/intranet?restablir={testimonio}"
    mensaje = EmailMessage()
    mensaje['Subject'] = 'Intranet SIO: canvi de contrasenya'
    mensaje['From'] = os.environ.get('SIO_SMTP_FROM', CONTACTO_DESTINO)
    mensaje['To'] = fila['email']
    mensaje.set_content(
        f"Hola, {fila['nombre']}:\n\n"
        f"Algú (segurament tu) ha demanat canviar la contrasenya de la intranet del SIO.\n"
        f"El teu usuari és: {fila['usuario']}\n\n"
        f"Per posar-ne una de nova, obre aquest enllaç (val durant una hora i només una vegada):\n\n"
        f"{enlace}\n\n"
        f"Si no ho has demanat tu, no cal que facis res: la contrasenya actual continua sent vàlida.\n\n"
        f"-- \nWeb del SIO (missatge automàtic, no contestis aquest correu)\n")
    try:
        enviar_correo(mensaje)
    except Exception as e:
        print("Error enviando el enlace de recuperación:", e)
        return jsonify({"error": "No se ha podido enviar el correo. Pídelo a un administrador"}), 502
    return respuesta


@app.route('/api/restablir', methods=['POST'])
def restablecer_contrasena():
    datos = request.get_json(silent=True) or {}
    nueva = str(datos.get('nueva', ''))
    try:
        contenido = serializador_enlaces().loads(str(datos.get('token', '')), max_age=VALIDEZ_ENLACE)
    except SignatureExpired:
        return jsonify({"error": "El enlace ha caducado. Pide uno nuevo"}), 400
    except BadSignature:
        return jsonify({"error": "El enlace no es válido"}), 400
    if len(nueva) < 8:
        return jsonify({"error": "La contraseña nueva debe tener al menos 8 caracteres"}), 400
    conexion = conectar_bd()
    fila = conexion.execute('SELECT id, usuario, password_hash FROM usuarios WHERE id = ? AND activo = 1',
                            (contenido.get('id'),)).fetchone()
    if not fila or not hmac.compare_digest(fila['password_hash'][-12:], str(contenido.get('h', ''))):
        conexion.close()
        return jsonify({"error": "Este enlace ya se ha usado. Pide uno nuevo"}), 400
    conexion.execute('UPDATE usuarios SET password_hash = ?, debe_cambiar = 0 WHERE id = ?',
                     (generate_password_hash(nueva), fila['id']))
    conexion.commit()
    conexion.close()
    return jsonify({"usuario": fila['usuario']})


@app.route('/api/mi-cuenta', methods=['GET', 'PUT'])
@requiere_login
def mi_cuenta():
    usuario_id = session.get('usuario_id')
    if usuario_id is None:
        return jsonify({"email": None})
    conexion = conectar_bd()
    if request.method == 'PUT':
        email, error = validar_email_usuario(conexion, (request.get_json(silent=True) or {}).get('email'), usuario_id)
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        conexion.execute('UPDATE usuarios SET email = ? WHERE id = ?', (email, usuario_id))
        conexion.commit()
    fila = conexion.execute('SELECT email FROM usuarios WHERE id = ?', (usuario_id,)).fetchone()
    conexion.close()
    return jsonify({"email": fila['email'] if fila else None})

# ---------------------------------------------------------------------------
# Memòria anual pública: xifres de l'any a partir del diari i del calendari
# ---------------------------------------------------------------------------
# Només xifres globals: cap nom, cap text de notes internes, ni teletreball,
# vacances o baixes. Les activitats destacades són les notes ja aprovades per
# a la web (/api/diario).
@app.route('/api/memoria', methods=['GET'])
def memoria_anual():
    hoy = date.today()
    try:
        anio = int(request.args.get('anio', hoy.year))
    except ValueError:
        return jsonify({"error": "Año no válido"}), 400
    if not 2000 <= anio <= hoy.year:
        return jsonify({"error": "Año no válido"}), 400
    desde, hasta = f'{anio}-01-01', f'{anio}-12-31'
    conexion = conectar_bd()
    notas = conexion.execute('SELECT tipo, proyecto_id, horas FROM notas WHERE fecha BETWEEN ? AND ?',
                             (desde, hasta)).fetchall()
    por_tipo = {}
    for n in notas:
        por_tipo[n['tipo']] = por_tipo.get(n['tipo'], 0) + 1
    sin_proyecto = [n for n in notas if n['proyecto_id'] is None]
    horas = [INTERVALOS_HORAS[n['horas']] for n in sin_proyecto if n['horas'] in INTERVALOS_HORAS]

    def dias_distintos(filas):
        dias = set()
        for f in filas:
            dias.update(d for d in dias_entre(max(f['inicio'], desde), min(f['fin'], hasta)))
        return len(dias)

    campanyas = conexion.execute("SELECT inicio, fin FROM calendario WHERE tipo = 'campanya' AND privada = 0 AND inicio <= ? AND fin >= ?",
                                 (hasta, desde)).fetchall()
    reservas = {r: conexion.execute('SELECT inicio, fin FROM reservas WHERE recurso = ? AND inicio <= ? AND fin >= ?',
                                    (r, hasta, desde)).fetchall() for r in RECURSOS}
    primero = conexion.execute(
        'SELECT MIN(f) FROM (SELECT MIN(fecha) AS f FROM notas UNION SELECT MIN(inicio) FROM calendario WHERE privada = 0 '
        'UNION SELECT MIN(inicio) FROM reservas)').fetchone()[0]
    conexion.close()
    return jsonify({
        'anio': anio,
        'anios': list(range(hoy.year, int(primero[:4]) - 1, -1)) if primero else [hoy.year],
        'actividades': len(notas),
        'por_tipo': por_tipo,
        'proyectos': len({n['proyecto_id'] for n in notas if n['proyecto_id'] is not None}),
        'encargos_sin_proyecto': len(sin_proyecto),
        'horas_sin_proyecto': {'min': sum(h[0] for h in horas), 'max': sum(h[1] for h in horas)},
        'dias_campanya': dias_distintos(campanyas),
        'dias_pelagia': dias_distintos(reservas['pelagia']),
        'dias_tanque': dias_distintos(reservas['tanc']),
        'prestamos': len(reservas['instrument']),
    })


# =======================================================
# EQUIPO (fichas de la página pública «Equipo SIO», editables desde la intranet)
# =======================================================
EQUIPO_DIR = os.path.join(os.path.dirname(DB_PATH), 'equipo')
EQUIPO_INICIAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'equipo_inicial.json')
IDIOMAS = ('ca', 'es', 'en')
ETIQUETAS_EQUIPO = ('liderazgo', 'ingenieria', 'soporte')
CAMPOS_EQUIPO = ['nombre', 'email', 'etiqueta', 'orden', 'visible'] + \
    [f'{c}_{l}' for c in ('cargo', 'descripcion') for l in IDIOMAS]


def crear_tablas_equipo_docs():
    conexion = conectar_bd()
    conexion.executescript(f"""
        CREATE TABLE IF NOT EXISTS equipo (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            orden INTEGER NOT NULL DEFAULT 0,
            nombre TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            etiqueta TEXT NOT NULL DEFAULT 'soporte',
            foto TEXT NOT NULL DEFAULT '',
            visible INTEGER NOT NULL DEFAULT 1,
            {', '.join(f"{c}_{l} TEXT NOT NULL DEFAULT ''" for c in ('cargo', 'descripcion') for l in IDIOMAS)},
            actualizado TEXT
        );
        CREATE TABLE IF NOT EXISTS documentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            descripcion TEXT NOT NULL DEFAULT '',
            categoria TEXT NOT NULL,
            fabricante TEXT NOT NULL DEFAULT '',
            formato TEXT NOT NULL,
            archivo TEXT NOT NULL,
            nombre_original TEXT NOT NULL,
            tamano INTEGER NOT NULL DEFAULT 0,
            usuario_id INTEGER,
            subido_por TEXT NOT NULL,
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS equipo_cargado (id INTEGER PRIMARY KEY CHECK (id = 1));
    """)
    # La primera vez se cargan las fichas que había en la web (una sola vez, aunque
    # los dos procesos de gunicorn arranquen a la vez)
    try:
        conexion.execute('BEGIN IMMEDIATE')
        if not conexion.execute('SELECT 1 FROM equipo_cargado').fetchone():
            with open(EQUIPO_INICIAL, encoding='utf-8') as f:
                for p in json_lib.load(f):
                    campos = list(p)
                    conexion.execute(
                        f"INSERT INTO equipo ({', '.join(campos)}) VALUES ({', '.join('?' * len(campos))})",
                        [p[c] for c in campos])
            conexion.execute('INSERT INTO equipo_cargado (id) VALUES (1)')
        conexion.commit()
    except sqlite3.OperationalError:
        conexion.rollback()
    conexion.close()
    os.makedirs(EQUIPO_DIR, exist_ok=True)
    os.makedirs(DOCS_DIR, exist_ok=True)


def ficha_equipo(fila):
    d = dict(fila)
    d['visible'] = bool(d['visible'])
    return d


def validar_ficha(datos, actual=None):
    ficha = dict(actual) if actual else {'orden': 99, 'visible': 1, 'email': '', 'etiqueta': 'soporte'}
    for campo in CAMPOS_EQUIPO:
        if campo in datos:
            ficha[campo] = datos[campo]
    ficha['nombre'] = str(ficha.get('nombre') or '').strip()
    if not ficha['nombre'] or len(ficha['nombre']) > 100:
        return None, "El nombre es obligatorio"
    ficha['email'] = str(ficha.get('email') or '').strip()
    if ficha['email'] and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', ficha['email']):
        return None, "Correo no válido"
    if ficha.get('etiqueta') not in ETIQUETAS_EQUIPO:
        return None, "Grupo no válido"
    try:
        ficha['orden'] = int(ficha.get('orden') or 0)
    except (TypeError, ValueError):
        return None, "Orden no válido"
    ficha['visible'] = 1 if ficha.get('visible') in (True, 1, '1') else 0
    for l in IDIOMAS:
        ficha[f'cargo_{l}'] = str(ficha.get(f'cargo_{l}') or '').strip()[:200]
        ficha[f'descripcion_{l}'] = str(ficha.get(f'descripcion_{l}') or '').strip()[:1500]
    if not any(ficha[f'cargo_{l}'] for l in IDIOMAS):
        return None, "Falta el cargo"
    return ficha, None


def borrar_foto_equipo(foto):
    if foto and foto.startswith('/api/equipo/fotos/'):
        try:
            os.remove(os.path.join(EQUIPO_DIR, foto.rsplit('/', 1)[1]))
        except FileNotFoundError:
            pass


@app.route('/api/equipo', methods=['GET', 'POST'])
def gestionar_equipo():
    if request.method == 'GET':
        # La web pública ve solo las fichas visibles; la intranet (?todas=1) las ve todas
        todas = request.args.get('todas') and session.get('autenticado')
        conexion = conectar_bd()
        filas = conexion.execute(
            'SELECT * FROM equipo' + ('' if todas else ' WHERE visible = 1') + ' ORDER BY orden, id').fetchall()
        conexion.close()
        # El correu també es veu a la web pública (la gent ha de poder contactar amb cada persona)
        return jsonify([ficha_equipo(f) for f in filas])
    return crear_ficha_equipo()


@requiere_login
def crear_ficha_equipo():
    ficha, error = validar_ficha(request.get_json(silent=True) or {})
    if error:
        return jsonify({"error": error}), 400
    campos = CAMPOS_EQUIPO
    conexion = conectar_bd()
    cursor = conexion.execute(
        f"INSERT INTO equipo ({', '.join(campos)}, actualizado) VALUES ({', '.join('?' * len(campos))}, datetime('now'))",
        [ficha[c] for c in campos])
    conexion.commit()
    fila = conexion.execute('SELECT * FROM equipo WHERE id = ?', (cursor.lastrowid,)).fetchone()
    conexion.close()
    return jsonify(ficha_equipo(fila)), 201


@app.route('/api/equipo/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_ficha_equipo(id):
    conexion = conectar_bd()
    actual = conexion.execute('SELECT * FROM equipo WHERE id = ?', (id,)).fetchone()
    if not actual:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if request.method == 'DELETE':
        if not session.get('es_admin'):
            conexion.close()
            return jsonify({"error": "Solo para administradores"}), 403
        conexion.execute('DELETE FROM equipo WHERE id = ?', (id,))
        conexion.commit()
        conexion.close()
        borrar_foto_equipo(actual['foto'])
        return '', 204
    ficha, error = validar_ficha(request.get_json(silent=True) or {}, actual)
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    conexion.execute(
        f"UPDATE equipo SET {', '.join(c + ' = ?' for c in CAMPOS_EQUIPO)}, actualizado = datetime('now') WHERE id = ?",
        [ficha[c] for c in CAMPOS_EQUIPO] + [id])
    conexion.commit()
    fila = conexion.execute('SELECT * FROM equipo WHERE id = ?', (id,)).fetchone()
    conexion.close()
    return jsonify(ficha_equipo(fila))


@app.route('/api/equipo/<int:id>/foto', methods=['POST'])
@requiere_login
def subir_foto_equipo(id):
    conexion = conectar_bd()
    actual = conexion.execute('SELECT foto FROM equipo WHERE id = ?', (id,)).fetchone()
    if not actual:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    fichero = request.files.get('foto')
    if not fichero:
        conexion.close()
        return jsonify({"error": "No se ha recibido ninguna foto"}), 400
    try:
        imagen = Image.open(fichero.stream)
        imagen.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        conexion.close()
        return jsonify({"error": "El archivo no es una imagen"}), 400
    # Cuadrada y centrada (la web la enseña en un círculo); sin EXIF
    imagen = ImageOps.exif_transpose(imagen)
    if imagen.mode not in ('RGB', 'RGBA'):
        imagen = imagen.convert('RGB')
    imagen = ImageOps.fit(imagen, (600, 600), centering=(0.5, 0.35))
    nombre = uuid.uuid4().hex + '.webp'
    imagen.save(os.path.join(EQUIPO_DIR, nombre), 'WEBP', quality=82, method=4)
    url = '/api/equipo/fotos/' + nombre
    conexion.execute("UPDATE equipo SET foto = ?, actualizado = datetime('now') WHERE id = ?", (url, id))
    conexion.commit()
    conexion.close()
    borrar_foto_equipo(actual['foto'])
    return jsonify({"foto": url}), 201


@app.route('/api/equipo/fotos/<nombre>', methods=['GET'])
def foto_equipo(nombre):
    if not re.fullmatch(r'[0-9a-f]{32}\.webp', nombre):
        return jsonify({"error": "No existe"}), 404
    return send_from_directory(EQUIPO_DIR, nombre, mimetype='image/webp', max_age=86400)


# =======================================================
# BIBLIOTECA DE DOCUMENTOS (archivos subidos desde la intranet; solo para el equipo)
# =======================================================
DOCS_DIR = os.path.join(os.path.dirname(DB_PATH), 'documentos')
EXTENSIONES_DOC = {
    'pdf': 'PDF', 'doc': 'DOC', 'docx': 'DOC', 'odt': 'DOC', 'rtf': 'DOC', 'txt': 'TXT',
    'xls': 'XLS', 'xlsx': 'XLS', 'ods': 'XLS', 'csv': 'XLS',
    'ppt': 'PPT', 'pptx': 'PPT', 'odp': 'PPT',
    'jpg': 'JPG', 'jpeg': 'JPG', 'png': 'PNG',
    'zip': 'ZIP', '7z': 'ZIP', 'rar': 'ZIP',
}
# Estos se abren en el navegador; el resto se descarga
EXTENSIONES_EN_LINEA = {'pdf', 'jpg', 'jpeg', 'png', 'txt'}


def puede_editar_doc(doc):
    if session.get('es_admin'):
        return True
    return doc['usuario_id'] is not None and doc['usuario_id'] == session.get('usuario_id')


def documento_json(fila):
    d = dict(fila)
    d.pop('archivo', None)
    d['enlace'] = f"/api/documentos/{d['id']}/archivo"
    d['puede_editar'] = puede_editar_doc(fila)
    return d


def validar_doc(datos, actual=None):
    doc = {c: (actual[c] if actual else '') for c in ('titulo', 'descripcion', 'categoria', 'fabricante')}
    for c in doc:
        if c in datos:
            doc[c] = str(datos[c] or '').strip()
    if not doc['titulo'] or not doc['categoria']:
        return None, "Rellena los campos obligatorios"
    if len(doc['titulo']) > 200 or len(doc['categoria']) > 100 or len(doc['fabricante']) > 100:
        return None, "Texto demasiado largo"
    doc['descripcion'] = doc['descripcion'][:2000]
    return doc, None


@app.route('/api/documentos', methods=['GET', 'POST'])
@requiere_login
def gestionar_documentos():
    conexion = conectar_bd()
    if request.method == 'GET':
        filas = conexion.execute('SELECT * FROM documentos ORDER BY categoria, fabricante, titulo').fetchall()
        conexion.close()
        return jsonify([documento_json(f) for f in filas])
    doc, error = validar_doc(request.form)
    fichero = request.files.get('archivo')
    if not error and not fichero:
        error = "No se ha recibido ningún archivo"
    extension = fichero.filename.rsplit('.', 1)[-1].lower() if fichero and '.' in fichero.filename else ''
    if not error and extension not in EXTENSIONES_DOC:
        error = "Tipo de archivo no permitido"
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    nombre = f'{uuid.uuid4().hex}.{extension}'
    ruta = os.path.join(DOCS_DIR, nombre)
    fichero.save(ruta)
    original = os.path.basename(fichero.filename.replace('\\', '/'))[:200] or nombre
    cursor = conexion.execute(
        'INSERT INTO documentos (titulo, descripcion, categoria, fabricante, formato, archivo, nombre_original, '
        'tamano, usuario_id, subido_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (doc['titulo'], doc['descripcion'], doc['categoria'], doc['fabricante'], EXTENSIONES_DOC[extension],
         nombre, original, os.path.getsize(ruta), session.get('usuario_id'), session.get('nombre') or ''))
    conexion.commit()
    fila = conexion.execute('SELECT * FROM documentos WHERE id = ?', (cursor.lastrowid,)).fetchone()
    conexion.close()
    return jsonify(documento_json(fila)), 201


@app.route('/api/documentos/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_documento(id):
    conexion = conectar_bd()
    actual = conexion.execute('SELECT * FROM documentos WHERE id = ?', (id,)).fetchone()
    if not actual:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if not puede_editar_doc(actual):
        conexion.close()
        return jsonify({"error": "Solo puede cambiarlo quien lo subió o un administrador"}), 403
    if request.method == 'DELETE':
        conexion.execute('DELETE FROM documentos WHERE id = ?', (id,))
        conexion.commit()
        conexion.close()
        try:
            os.remove(os.path.join(DOCS_DIR, actual['archivo']))
        except FileNotFoundError:
            pass
        return '', 204
    doc, error = validar_doc(request.get_json(silent=True) or {}, actual)
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    conexion.execute('UPDATE documentos SET titulo = ?, descripcion = ?, categoria = ?, fabricante = ? WHERE id = ?',
                     (doc['titulo'], doc['descripcion'], doc['categoria'], doc['fabricante'], id))
    conexion.commit()
    fila = conexion.execute('SELECT * FROM documentos WHERE id = ?', (id,)).fetchone()
    conexion.close()
    return jsonify(documento_json(fila))


@app.route('/api/documentos/<int:id>/archivo', methods=['GET'])
@requiere_login
def archivo_documento(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT archivo, nombre_original FROM documentos WHERE id = ?', (id,)).fetchone()
    conexion.close()
    if not fila:
        return jsonify({"error": "No existe"}), 404
    extension = fila['archivo'].rsplit('.', 1)[-1]
    respuesta = send_from_directory(DOCS_DIR, fila['archivo'], download_name=fila['nombre_original'],
                                    as_attachment=extension not in EXTENSIONES_EN_LINEA, max_age=0)
    respuesta.headers['Cache-Control'] = 'private, no-cache'
    respuesta.headers['X-Content-Type-Options'] = 'nosniff'
    return respuesta


crear_tablas_equipo_docs()


# ---------------------------------------------------------------------------
# COMPRES (del departament i dels projectes)
# Llista compartida del que cal comprar. Cada article és d'un proveïdor (configurable:
# comanda mínima per no pagar ports, ports i correu per demanar pressupost) i d'un projecte
# o del departament (proyecto_id NULL). Quan un proveïdor arriba al mínim es pot enviar la
# petició de pressupost; el que s'envia passa a l'historial (i en surten les despeses).
# Tothom pot apuntar coses per al departament i per a qualsevol projecte; cada compte
# (el departament o un projecte) fa la seva pròpia comanda.
# ---------------------------------------------------------------------------
PROVEEDOR_INICIAL = {
    'nombre': 'RS Components',
    'minimo': float(os.environ.get('SIO_COMPRAS_MINIMO', '95')),
    'portes': 16.0,
    'email': os.environ.get('SIO_COMPRAS_DESTINO', 'Ofertas@rs.rsgroup.com'),
}
PATRON_EMAIL = re.compile(r'^[^@\s,;<>"]+@[^@\s,;<>"]+\.[A-Za-z]{2,}$')


def crear_tablas_compras():
    conexion = conectar_bd()
    conexion.executescript("""
        CREATE TABLE IF NOT EXISTS compras_proveedores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL UNIQUE COLLATE NOCASE,
            minimo REAL NOT NULL DEFAULT 0,     -- comanda mínima (€ sense IVA) per no pagar ports
            portes REAL NOT NULL DEFAULT 0,     -- ports si no s'hi arriba (informatiu)
            email TEXT NOT NULL DEFAULT '',     -- on s'envia la petició de pressupost ('' = no s'envia correu)
            creado_por TEXT NOT NULL DEFAULT '',
            creado_por_id INTEGER,
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS compras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT NOT NULL DEFAULT (date('now')),
            usuario_id INTEGER REFERENCES usuarios(id),
            pedido_por TEXT NOT NULL,
            descripcion TEXT NOT NULL,
            cantidad INTEGER NOT NULL DEFAULT 1,
            proveedor TEXT NOT NULL DEFAULT 'RS Components',
            referencia TEXT NOT NULL DEFAULT '',
            precio REAL,
            envio_id INTEGER REFERENCES compras_envios(id),  -- NULL = pendent
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS compras_envios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT NOT NULL DEFAULT (datetime('now')),
            enviado_por TEXT NOT NULL,
            destinatario TEXT NOT NULL,
            total REAL NOT NULL,
            articulos INTEGER NOT NULL
        );
    """)
    # Columnes noves (dades anteriors: tot era de RS i sense projecte)
    nuevas = (('compras', 'proveedor_id', 'INTEGER REFERENCES compras_proveedores(id)'),
              ('compras', 'proyecto_id', 'INTEGER REFERENCES proyectos(id)'),
              ('compras', 'solicitante_id', 'INTEGER REFERENCES usuarios(id)'),  # qui ho demana (pot no ser qui ho apunta)
              ('compras_envios', 'proveedor_id', 'INTEGER REFERENCES compras_proveedores(id)'),
              ('compras_envios', 'proveedor', "TEXT NOT NULL DEFAULT ''"),
              ('compras_envios', 'proyecto_id', 'INTEGER REFERENCES proyectos(id)'),  # NULL = departament
              # Data d'una petició ja enviada que s'ha tornat a pendents per afegir-hi coses: la petició nova
              # al proveïdor diu que substitueix aquella ('' = res)
              ('compras', 'substitueix', "TEXT NOT NULL DEFAULT ''"),
              ('compras_envios', 'oferta', "TEXT NOT NULL DEFAULT ''"))  # nº de l'oferta del proveïdor aplicada
    for tabla, columna, definicion in nuevas:
        if columna not in [f['name'] for f in conexion.execute(f'PRAGMA table_info({tabla})')]:
            try:
                conexion.execute(f'ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}')
            except sqlite3.OperationalError:
                pass  # l'altre procés de gunicorn l'ha afegida alhora
    conexion.execute('INSERT OR IGNORE INTO compras_proveedores (nombre, minimo, portes, email) VALUES (?, ?, ?, ?)',
                     (PROVEEDOR_INICIAL['nombre'], PROVEEDOR_INICIAL['minimo'], PROVEEDOR_INICIAL['portes'], PROVEEDOR_INICIAL['email']))
    # Articles antics sense proveedor_id: es lliguen pel nom (si el proveïdor no existeix, es crea)
    for (nombre,) in conexion.execute('SELECT DISTINCT proveedor FROM compras WHERE proveedor_id IS NULL').fetchall():
        nombre_ok = (nombre or '').strip() or PROVEEDOR_INICIAL['nombre']
        conexion.execute('INSERT OR IGNORE INTO compras_proveedores (nombre) VALUES (?)', (nombre_ok,))
        pid = conexion.execute('SELECT id FROM compras_proveedores WHERE nombre = ?', (nombre_ok,)).fetchone()['id']
        conexion.execute('UPDATE compras SET proveedor_id = ? WHERE proveedor_id IS NULL AND proveedor IS ?', (pid, nombre))
    rs = conexion.execute('SELECT id FROM compras_proveedores WHERE nombre = ?', (PROVEEDOR_INICIAL['nombre'],)).fetchone()['id']
    conexion.execute('UPDATE compras_envios SET proveedor_id = ?, proveedor = ? WHERE proveedor_id IS NULL',
                     (rs, PROVEEDOR_INICIAL['nombre']))
    conexion.execute('UPDATE compras SET solicitante_id = usuario_id WHERE solicitante_id IS NULL')
    conexion.commit()
    conexion.close()


crear_tablas_compras()


def importe(f):
    return round((f['precio'] or 0) * f['cantidad'], 2)


def resumen_compras(conexion):
    yo, admin = session.get('usuario_id'), bool(session.get('es_admin'))
    proyectos = {p['id']: p['titulo'] for p in conexion.execute('SELECT id, titulo FROM proyectos')}
    usuarios = [dict(u) for u in conexion.execute('SELECT id, nombre FROM usuarios WHERE activo = 1 ORDER BY nombre')]
    proveedores = [dict(p) for p in conexion.execute('SELECT * FROM compras_proveedores ORDER BY nombre')]
    filas = [dict(f) for f in conexion.execute('SELECT * FROM compras ORDER BY fecha, id')]
    nombres = {p['id']: p['nombre'] for p in proveedores}
    for f in filas:
        f['proveedor'] = nombres.get(f['proveedor_id'], f['proveedor'])
        f['proyecto'] = proyectos.get(f['proyecto_id'], '')
        f['importe'] = importe(f)
        f['editable'] = admin or f['usuario_id'] == yo
    pendientes = [f for f in filas if f['envio_id'] is None]
    for pv in proveedores:
        suyos = [f for f in pendientes if f['proveedor_id'] == pv['id']]
        pv['pendientes'] = len(suyos)
        pv['total'] = round(sum(f['importe'] for f in suyos), 2)
        pv['en_uso'] = any(f['proveedor_id'] == pv['id'] for f in filas)
        pv['borrable'] = not pv['en_uso'] and (admin or (pv['creado_por_id'] is not None and pv['creado_por_id'] == yo))
    envios = [dict(e) for e in conexion.execute('SELECT * FROM compras_envios ORDER BY id DESC LIMIT 50')]
    for e in envios:
        e['items'] = [f for f in filas if f['envio_id'] == e['id']]
    # Despeses: pendent i demanat per projecte (proyecto_id None = departament)
    gastos = {}
    for f in filas:
        g = gastos.setdefault(f['proyecto_id'], {'proyecto_id': f['proyecto_id'], 'proyecto': f['proyecto'],
                                                 'pendiente': 0.0, 'pedido': 0.0})
        g['pedido' if f['envio_id'] else 'pendiente'] += f['importe']
    gastos = sorted(({**g, 'pendiente': round(g['pendiente'], 2), 'pedido': round(g['pedido'], 2),
                      'total': round(g['pendiente'] + g['pedido'], 2)} for g in gastos.values()),
                    key=lambda g: (g['proyecto_id'] is not None, g['proyecto'].lower()))
    return {
        'proveedores': proveedores,
        'pendientes': pendientes,
        'envios': envios,
        'gastos': gastos,
        'total_pendiente': round(sum(f['importe'] for f in pendientes), 2),
        'total_pedido': round(sum(f['importe'] for f in filas if f['envio_id']), 2),
        'proyectos': [{'id': i, 'titulo': t} for i, t in sorted(proyectos.items(), key=lambda x: x[1].lower())],
        'usuarios': usuarios,
        'es_admin': admin,
        'correo_configurado': bool(os.environ.get('SIO_SMTP_HOST')),
    }


def validar_compra(conexion, datos):
    descripcion = str(datos.get('descripcion', '') or '').strip()
    referencia = str(datos.get('referencia', '') or '').strip()
    if not descripcion:
        return None, "Escribe qué se necesita"
    if len(descripcion) > 300 or len(referencia) > 60:
        return None, "Algún campo es demasiado largo"
    try:
        cantidad = int(datos.get('cantidad', 1))
    except (TypeError, ValueError):
        return None, "Cantidad no válida"
    if not 1 <= cantidad <= 9999:
        return None, "Cantidad no válida"
    # Preu unitari sense IVA: obligatori, perquè sense preu no se sap si s'arriba al mínim
    precio = datos.get('precio')
    if precio in ('', None):
        return None, "Pon el precio unitario sin IVA"
    try:
        precio = round(float(str(precio).replace(',', '.')), 2)
    except ValueError:
        return None, "Precio no válido"
    if not 0 < precio <= 100000:
        return None, "Precio no válido"
    try:
        proveedor = conexion.execute('SELECT * FROM compras_proveedores WHERE id = ?', (int(datos.get('proveedor_id')),)).fetchone()
    except (TypeError, ValueError):
        proveedor = None
    if not proveedor:
        return None, "Elige el proveedor"
    proyecto_id = datos.get('proyecto_id')
    if proyecto_id in ('', None):
        proyecto_id = None
    else:
        try:
            proyecto_id = int(proyecto_id)
        except (TypeError, ValueError):
            return None, "Proyecto no válido"
        if not conexion.execute('SELECT 1 FROM proyectos WHERE id = ?', (proyecto_id,)).fetchone():
            return None, "El proyecto no existe"
    solicitante = None
    if datos.get('solicitante_id') not in ('', None):
        try:
            solicitante = conexion.execute('SELECT id, nombre FROM usuarios WHERE id = ? AND activo = 1',
                                           (int(datos.get('solicitante_id')),)).fetchone()
        except (TypeError, ValueError):
            solicitante = None
        if not solicitante:
            return None, "Elige quién lo pide"
    if solicitante is None:
        solicitante = {'id': session.get('usuario_id'), 'nombre': session.get('nombre') or ADMIN_USER}
    return (descripcion, cantidad, proveedor['nombre'], referencia, precio, proveedor['id'], proyecto_id,
            solicitante['id'], solicitante['nombre']), None


@app.route('/api/compras', methods=['GET', 'POST'])
@requiere_login
def gestionar_compras():
    conexion = conectar_bd()
    igual = None
    if request.method == 'POST':
        valores, error = validar_compra(conexion, request.get_json(silent=True) or {})
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        descripcion, cantidad, _, referencia, _, proveedor_id, proyecto_id, _, _ = valores
        # Si ja hi ha el mateix pendent (mateix proveïdor i compte, i mateixa referència o, sense
        # referència, la mateixa descripció), se suma a aquella línia: al proveïdor no li arriben repetides
        igual = conexion.execute(
            'SELECT id, cantidad FROM compras WHERE envio_id IS NULL AND proveedor_id = ? AND proyecto_id IS ? AND '
            "(CASE WHEN ? != '' THEN lower(referencia) = lower(?) ELSE referencia = '' AND lower(descripcion) = lower(?) END) "
            'ORDER BY id LIMIT 1', (proveedor_id, proyecto_id, referencia, referencia, descripcion)).fetchone()
        if igual:
            conexion.execute('UPDATE compras SET cantidad = ? WHERE id = ?', (min(9999, igual['cantidad'] + cantidad), igual['id']))
        else:
            conexion.execute(
                'INSERT INTO compras (usuario_id, descripcion, cantidad, proveedor, referencia, precio, proveedor_id, proyecto_id,'
                ' solicitante_id, pedido_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (session.get('usuario_id'),) + valores)
        conexion.commit()
    respuesta = resumen_compras(conexion)
    if request.method == 'POST' and igual:
        respuesta['sumado'] = igual['id']
    conexion.close()
    return jsonify(respuesta), (201 if request.method == 'POST' else 200)


@app.route('/api/compras/<int:id>/cantidad', methods=['PUT'])
@requiere_login
def cambiar_cantidad_compra(id):
    """Canviar només la quantitat d'un article pendent (sense tornar a enviar totes les dades)."""
    try:
        cantidad = int((request.get_json(silent=True) or {}).get('cantidad'))
    except (TypeError, ValueError):
        cantidad = 0
    if not 1 <= cantidad <= 9999:
        return jsonify({"error": "Cantidad no válida"}), 400
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM compras WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if not session.get('es_admin') and fila['usuario_id'] != session.get('usuario_id'):
        conexion.close()
        return jsonify({"error": "Solo puedes cambiar lo que has apuntado tú"}), 403
    if fila['envio_id'] is not None:
        conexion.close()
        return jsonify({"error": "Ya se ha enviado y no se puede cambiar"}), 409
    conexion.execute('UPDATE compras SET cantidad = ? WHERE id = ?', (cantidad, id))
    conexion.commit()
    respuesta = resumen_compras(conexion)
    conexion.close()
    return jsonify(respuesta)


@app.route('/api/compras/<int:id>/real', methods=['PUT'])
@requiere_login
def corregir_compra_enviada(id):
    """Preu unitari (sense IVA) i unitats que s'han pagat de veritat d'un article ja demanat: perquè l'historial
    i les despeses siguin el que s'ha gastat. Qualsevol del personal ho pot corregir (és un fet, no una petició)."""
    datos = request.get_json(silent=True) or {}
    try:
        cantidad = int(datos.get('cantidad'))
        precio = round(float(str(datos.get('precio')).replace(',', '.')), 4)
    except (TypeError, ValueError):
        return jsonify({"error": "Precio no válido"}), 400
    if not 1 <= cantidad <= 9999:
        return jsonify({"error": "Cantidad no válida"}), 400
    if not 0 < precio <= 100000:
        return jsonify({"error": "Precio no válido"}), 400
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM compras WHERE id = ?', (id,)).fetchone()
    if not fila or fila['envio_id'] is None:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    conexion.execute('UPDATE compras SET cantidad = ?, precio = ? WHERE id = ?', (cantidad, precio, id))
    recalcular_envio(conexion, fila['envio_id'])
    conexion.commit()
    respuesta = resumen_compras(conexion)
    conexion.close()
    return jsonify(respuesta)


def recalcular_envio(conexion, envio_id):
    """Després de treure un article de l'historial: actualitza el total o esborra l'enviament buit."""
    items = conexion.execute('SELECT precio, cantidad FROM compras WHERE envio_id = ?', (envio_id,)).fetchall()
    if not items:
        conexion.execute('DELETE FROM compras_envios WHERE id = ?', (envio_id,))
    else:
        conexion.execute('UPDATE compras_envios SET total = ?, articulos = ? WHERE id = ?',
                         (round(sum(importe(f) for f in items), 2), len(items), envio_id))


# ---------- Oferta del proveïdor (PDF de RS): preus i quantitats reals de la comanda ----------
PATRON_CODIGO_RS = re.compile(r'(?<![\d-])(\d{3}-\d{3,4})(?![\d-])')
# Quantitat demanada, preu unitari i valor total de la línia: «6 6,15 36,90», «1 0,667 8,00», «2 1.234,50 2.469,00»
PATRON_LINEA_OFERTA = re.compile(r'(?<![\d,.])(\d{1,5})\s+(\d{1,3}(?:\.\d{3})*,\d+)\s+(\d{1,3}(?:\.\d{3})*,\d{2})(?![\d,])')


def numero_es(texto):
    return float(texto.replace('.', '').replace(',', '.'))


def normalizar_ref(ref):
    return re.sub(r'[^0-9a-z]', '', str(ref or '').lower())


def leer_oferta_pdf(datos_pdf):
    """Llegeix una oferta en PDF de RS: nº d'oferta, total net i, per a cada codi RS, la quantitat que
    serviran, el preu unitari i el total de la línia. El preu que es desa és total / quantitat, perquè
    quadri amb el que es paga (p. ex. una bossa de 12 piles: 1 × 8,00 i no 1 × 0,667)."""
    from pypdf import PdfReader
    import io
    texto = '\n'.join((p.extract_text() or '') for p in PdfReader(io.BytesIO(datos_pdf)).pages)
    inicio = texto.find('Líneas de la oferta')
    cuerpo = texto[inicio:] if inicio >= 0 else texto
    codigos = list(PATRON_CODIGO_RS.finditer(cuerpo))
    lineas = []
    for i, m in enumerate(codigos):
        tramo = cuerpo[m.end():codigos[i + 1].start() if i + 1 < len(codigos) else len(cuerpo)]
        n = PATRON_LINEA_OFERTA.search(tramo)
        if not n:
            continue
        cantidad, unitario, total = int(n.group(1)), numero_es(n.group(2)), numero_es(n.group(3))
        if cantidad < 1:
            continue
        precio = unitario if abs(unitario * cantidad - total) < 0.015 else round(total / cantidad, 4)
        lineas.append({'codigo': m.group(1), 'cantidad': cantidad, 'precio': precio, 'total': total})
    numero = re.search(r'N[ºo°]\s*Oferta:\s*(\S+)', texto)
    neto = re.search(r'Valor Neto Total[^\n]*\n\s*([\d.]+,\d{2})', texto)
    return {'oferta': numero.group(1) if numero else '', 'neto': numero_es(neto.group(1)) if neto else None,
            'lineas': lineas}


@app.route('/api/compras/envios/<int:id>/oferta', methods=['POST'])
@requiere_login
def leer_oferta_envio(id):
    """Compara una comanda enviada amb el PDF de l'oferta del proveïdor. No canvia res: retorna què canviaria."""
    conexion = conectar_bd()
    envio = conexion.execute('SELECT * FROM compras_envios WHERE id = ?', (id,)).fetchone()
    items = [dict(f) for f in conexion.execute('SELECT * FROM compras WHERE envio_id = ? ORDER BY id', (id,))]
    conexion.close()
    if not envio:
        return jsonify({"error": "No existe"}), 404
    archivo = request.files.get('archivo')
    datos_pdf = archivo.read(15 * 1024 * 1024 + 1) if archivo else b''
    if not datos_pdf.startswith(b'%PDF') or len(datos_pdf) > 15 * 1024 * 1024:
        return jsonify({"error": "Sube el PDF de la oferta"}), 400
    try:
        oferta = leer_oferta_pdf(datos_pdf)
    except Exception as e:
        print(f"Error leyendo la oferta: {e}", flush=True)
        return jsonify({"error": "No se ha podido leer el PDF"}), 400
    if not oferta['lineas']:
        return jsonify({"error": "No se han encontrado líneas de oferta en el PDF"}), 400
    por_ref = {}
    for l in oferta['lineas']:
        por_ref.setdefault(normalizar_ref(l['codigo']), l)
    usados, cambios, sin_oferta = set(), [], []
    for a in items:
        l = por_ref.get(normalizar_ref(a['referencia'])) if a['referencia'] else None
        if not l:
            sin_oferta.append({'id': a['id'], 'descripcion': a['descripcion'], 'referencia': a['referencia']})
            continue
        usados.add(normalizar_ref(l['codigo']))
        cambios.append({'id': a['id'], 'descripcion': a['descripcion'], 'referencia': a['referencia'],
                        'cantidad': a['cantidad'], 'precio': a['precio'], 'importe': importe(a),
                        'nueva_cantidad': l['cantidad'], 'nuevo_precio': l['precio'], 'nuevo_importe': l['total'],
                        'cambia': a['cantidad'] != l['cantidad'] or abs((a['precio'] or 0) - l['precio']) > 0.004})
    solo_oferta = [l for l in oferta['lineas'] if normalizar_ref(l['codigo']) not in usados]
    return jsonify({'oferta': oferta['oferta'], 'neto': oferta['neto'], 'cambios': cambios,
                    'sin_oferta': sin_oferta, 'solo_oferta': solo_oferta})


@app.route('/api/compras/envios/<int:id>/oferta/aplicar', methods=['POST'])
@requiere_login
def aplicar_oferta_envio(id):
    """Desa a la comanda les quantitats i els preus de l'oferta (els que ha retornat la lectura del PDF)."""
    datos = request.get_json(silent=True) or {}
    conexion = conectar_bd()
    envio = conexion.execute('SELECT * FROM compras_envios WHERE id = ?', (id,)).fetchone()
    if not envio:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    ids = {f['id'] for f in conexion.execute('SELECT id FROM compras WHERE envio_id = ?', (id,))}
    valores = []
    for c in datos.get('cambios') or []:
        try:
            cid, cantidad, precio = int(c['id']), int(c['cantidad']), round(float(c['precio']), 4)
        except (KeyError, TypeError, ValueError):
            conexion.close()
            return jsonify({"error": "Datos no válidos"}), 400
        if cid not in ids or not 1 <= cantidad <= 9999 or not 0 < precio <= 100000:
            conexion.close()
            return jsonify({"error": "Datos no válidos"}), 400
        valores.append((cantidad, precio, cid))
    conexion.executemany('UPDATE compras SET cantidad = ?, precio = ? WHERE id = ?', valores)
    conexion.execute('UPDATE compras_envios SET oferta = ? WHERE id = ?', (str(datos.get('oferta') or '')[:40], id))
    recalcular_envio(conexion, id)
    conexion.commit()
    respuesta = resumen_compras(conexion)
    conexion.close()
    return jsonify(respuesta)


@app.route('/api/compras/envios/<int:id>/reabrir', methods=['POST'])
@requiere_login
def reabrir_envio(id):
    """Torna a pendents una comanda ja enviada a pressupostar (p. ex. per afegir-hi coses). Els articles
    tornen a la llista (si ja hi ha el mateix pendent, se suma la quantitat) i l'enviament surt de l'historial.
    Quan es torni a enviar, la petició al proveïdor dirà que substitueix l'anterior."""
    conexion = conectar_bd()
    envio = conexion.execute('SELECT * FROM compras_envios WHERE id = ?', (id,)).fetchone()
    if not envio:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    anterior = envio['fecha'] if envio['destinatario'] else ''  # només si es va enviar correu al proveïdor
    for a in conexion.execute('SELECT * FROM compras WHERE envio_id = ? ORDER BY id', (id,)).fetchall():
        igual = conexion.execute(
            'SELECT id, cantidad FROM compras WHERE envio_id IS NULL AND proveedor_id IS ? AND proyecto_id IS ? AND '
            "(CASE WHEN ? != '' THEN lower(referencia) = lower(?) ELSE referencia = '' AND lower(descripcion) = lower(?) END) "
            'ORDER BY id LIMIT 1', (a['proveedor_id'], a['proyecto_id'], a['referencia'], a['referencia'], a['descripcion'])).fetchone()
        if igual:
            conexion.execute('UPDATE compras SET cantidad = ?, substitueix = ? WHERE id = ?',
                             (min(9999, igual['cantidad'] + a['cantidad']), anterior, igual['id']))
            conexion.execute('DELETE FROM compras WHERE id = ?', (a['id'],))
        else:
            conexion.execute('UPDATE compras SET envio_id = NULL, substitueix = ? WHERE id = ?', (anterior, a['id']))
    conexion.execute('DELETE FROM compras_envios WHERE id = ?', (id,))
    conexion.commit()
    respuesta = resumen_compras(conexion)
    conexion.close()
    return jsonify(respuesta)


@app.route('/api/compras/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_compra(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM compras WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if not session.get('es_admin') and fila['usuario_id'] != session.get('usuario_id'):
        conexion.close()
        return jsonify({"error": "Solo puedes cambiar lo que has apuntado tú"}), 403
    if request.method == 'DELETE':
        # També des de l'historial, si al final no es va comprar
        conexion.execute('DELETE FROM compras WHERE id = ?', (id,))
        if fila['envio_id'] is not None:
            recalcular_envio(conexion, fila['envio_id'])
    else:
        if fila['envio_id'] is not None:
            conexion.close()
            return jsonify({"error": "Ya se ha enviado y no se puede cambiar"}), 409
        valores, error = validar_compra(conexion, request.get_json(silent=True) or {})
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        conexion.execute('UPDATE compras SET descripcion = ?, cantidad = ?, proveedor = ?, referencia = ?, precio = ?, '
                         'proveedor_id = ?, proyecto_id = ?, solicitante_id = ?, pedido_por = ? WHERE id = ?', valores + (id,))
    conexion.commit()
    respuesta = resumen_compras(conexion)
    conexion.close()
    return jsonify(respuesta)


# ---------- Proveïdors (qualsevol del personal en pot afegir i ajustar les condicions) ----------
def validar_proveedor(datos):
    nombre = str(datos.get('nombre', '') or '').strip()
    email = str(datos.get('email', '') or '').strip()
    if not nombre:
        return None, "Escribe el nombre del proveedor"
    if len(nombre) > 100:
        return None, "Algún campo es demasiado largo"
    if email and not PATRON_EMAIL.match(email):
        return None, "Correo no válido"
    try:
        minimo = round(float(str(datos.get('minimo') or 0).replace(',', '.')), 2)
        portes = round(float(str(datos.get('portes') or 0).replace(',', '.')), 2)
    except ValueError:
        return None, "Importe no válido"
    if not (0 <= minimo <= 100000 and 0 <= portes <= 10000):
        return None, "Importe no válido"
    return (nombre, minimo, portes, email), None


@app.route('/api/compras/proveedores', methods=['POST'])
@requiere_login
def crear_proveedor():
    valores, error = validar_proveedor(request.get_json(silent=True) or {})
    if error:
        return jsonify({"error": error}), 400
    conexion = conectar_bd()
    if conexion.execute('SELECT 1 FROM compras_proveedores WHERE nombre = ?', (valores[0],)).fetchone():
        conexion.close()
        return jsonify({"error": "Ya existe un proveedor con este nombre"}), 409
    conexion.execute('INSERT INTO compras_proveedores (nombre, minimo, portes, email, creado_por, creado_por_id) VALUES (?, ?, ?, ?, ?, ?)',
                     valores + (session.get('nombre') or ADMIN_USER or '', session.get('usuario_id')))
    conexion.commit()
    respuesta = resumen_compras(conexion)
    conexion.close()
    return jsonify(respuesta), 201


@app.route('/api/compras/proveedores/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_proveedor(id):
    conexion = conectar_bd()
    pv = conexion.execute('SELECT * FROM compras_proveedores WHERE id = ?', (id,)).fetchone()
    if not pv:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if request.method == 'DELETE':
        if not session.get('es_admin') and pv['creado_por_id'] != session.get('usuario_id'):
            conexion.close()
            return jsonify({"error": "Solo puede borrarlo quien lo creó o un administrador"}), 403
        if conexion.execute('SELECT 1 FROM compras WHERE proveedor_id = ?', (id,)).fetchone():
            conexion.close()
            return jsonify({"error": "Este proveedor tiene compras: no se puede borrar"}), 409
        conexion.execute('DELETE FROM compras_proveedores WHERE id = ?', (id,))
    else:
        valores, error = validar_proveedor(request.get_json(silent=True) or {})
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        if conexion.execute('SELECT 1 FROM compras_proveedores WHERE nombre = ? AND id != ?', (valores[0], id)).fetchone():
            conexion.close()
            return jsonify({"error": "Ya existe un proveedor con este nombre"}), 409
        conexion.execute('UPDATE compras_proveedores SET nombre = ?, minimo = ?, portes = ?, email = ? WHERE id = ?', valores + (id,))
        conexion.execute('UPDATE compras SET proveedor = ? WHERE proveedor_id = ?', (valores[0], id))
    conexion.commit()
    respuesta = resumen_compras(conexion)
    conexion.close()
    return jsonify(respuesta)


def texto_peticion(articulos, proveedor, nombre, correo, proyecto=''):
    lineas = []
    anteriores = sorted({a['substitueix'] for a in articulos if a.get('substitueix')})
    for n, a in enumerate(articulos, 1):
        ref = f"Ref. {a['referencia']}" if a['referencia'] else 'Sin referencia'
        lineas.append(f"{n}. {ref} | Cantidad: {a['cantidad']} | {a['descripcion']}")
    contacto = f"{nombre}" + (f" <{correo}>" if correo else '')
    return (
        "Buenos días:\n\n"
        "Desde el Servicio de Ingeniería Oceanográfica del Institut de Ciències del Mar (ICM-CSIC) "
        f"les solicitamos una cotización de los siguientes artículos ({proveedor})"
        + (f" para el proyecto {proyecto}" if proyecto else '') + ":\n\n"
        + (f"Esta solicitud sustituye a la que les enviamos el {' y el '.join(date.fromisoformat(d[:10]).strftime('%d/%m/%Y') for d in anteriores)}: "
           "hemos añadido artículos. Les rogamos que nos envíen una única oferta con todo.\n\n" if anteriores else '')
        + "\n".join(lineas) +
        "\n\nLes agradeceríamos que en la oferta indicaran el precio unitario, el plazo de entrega "
        "y los gastos de envío, si los hay.\n\n"
        "Muchas gracias.\n\n"
        f"{contacto}\n"
        "Servicio de Ingeniería Oceanográfica (SIO)\n"
        "Institut de Ciències del Mar (ICM-CSIC)\n"
        "Passeig Marítim de la Barceloneta, 37-49\n"
        "08003 Barcelona\n"
    )


@app.route('/api/compras/enviar/<int:proveedor_id>', methods=['POST'])
@requiere_login
def enviar_compras(proveedor_id):
    """Comanda d'un proveïdor per al departament (proyecto_id null) o per a un projecte: cadascú
    paga la seva, així que el mínim compta per separat. Si el proveïdor té correu, s'hi envia la
    petició de pressupost; si no, només es marca com a demanada. Per sota del mínim només amb
    «forzar» (es pagaran ports)."""
    datos = request.get_json(silent=True) or {}
    conexion = conectar_bd()
    pv = conexion.execute('SELECT * FROM compras_proveedores WHERE id = ?', (proveedor_id,)).fetchone()
    if not pv:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    proyecto = None
    if datos.get('proyecto_id') not in ('', None):
        try:
            proyecto = conexion.execute('SELECT id, titulo FROM proyectos WHERE id = ?', (int(datos['proyecto_id']),)).fetchone()
        except (TypeError, ValueError):
            proyecto = None
        if not proyecto:
            conexion.close()
            return jsonify({"error": "El proyecto no existe"}), 404
    articulos = [dict(f) for f in conexion.execute(
        'SELECT * FROM compras WHERE envio_id IS NULL AND proveedor_id = ? AND proyecto_id IS ? ORDER BY fecha, id',
        (proveedor_id, proyecto['id'] if proyecto else None))]
    total = round(sum(importe(f) for f in articulos), 2)
    if not articulos:
        conexion.close()
        return jsonify({"error": "No hay nada pendiente de este proveedor"}), 400
    if total < pv['minimo'] and not datos.get('forzar'):
        conexion.close()
        return jsonify({"error": "Todavía no se llega al importe mínimo"}), 400
    usuario = conexion.execute('SELECT nombre, email FROM usuarios WHERE id = ?', (session.get('usuario_id'),)).fetchone()
    nombre = (usuario['nombre'] if usuario else None) or session.get('nombre') or ADMIN_USER
    correo = (usuario['email'] if usuario else '') or ''
    destinatario = ''
    if pv['email']:
        if not os.environ.get('SIO_SMTP_HOST'):
            conexion.close()
            return jsonify({"error": "Envío no configurado en el servidor"}), 503
        mensaje = EmailMessage()
        mensaje['Subject'] = 'Solicitud de cotización - ICM-CSIC (Servicio de Ingeniería Oceanográfica)'
        mensaje['From'] = os.environ.get('SIO_SMTP_FROM', CONTACTO_DESTINO)
        mensaje['To'] = pv['email']
        copia = [c for c in {correo, CONTACTO_DESTINO} if c]
        if copia:
            mensaje['Cc'] = ', '.join(sorted(copia))
        mensaje['Reply-To'] = correo or CONTACTO_DESTINO
        mensaje.set_content(texto_peticion(articulos, pv['nombre'], nombre, correo, proyecto['titulo'] if proyecto else ''))
        try:
            enviar_correo(mensaje)
        except Exception as e:
            print(f"Error enviando la petición de compras: {e}", flush=True)
            conexion.close()
            return jsonify({"error": "No se ha podido enviar el correo"}), 502
        destinatario = pv['email']
    cursor = conexion.execute(
        'INSERT INTO compras_envios (enviado_por, destinatario, total, articulos, proveedor_id, proveedor, proyecto_id)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?)',
        (nombre, destinatario, total, len(articulos), pv['id'], pv['nombre'], proyecto['id'] if proyecto else None))
    conexion.executemany("UPDATE compras SET envio_id = ?, substitueix = '' WHERE id = ?", [(cursor.lastrowid, a['id']) for a in articulos])
    conexion.commit()
    respuesta = resumen_compras(conexion)
    conexion.close()
    return jsonify(respuesta)


# ---------------------------------------------------------------------------
# PÀGINES DE DOCUMENTACIÓ (wiki interna)
# Documents escrits directament a la intranet (HTML de l'editor). Només per al
# personal amb sessió. Cada desament queda a paginas_versiones (qui i quan) i es
# pot recuperar. No s'hi poden escriure contrasenyes (es rebutja el desament).
# ---------------------------------------------------------------------------
MAX_PAGINA_BYTES = 8 * 1024 * 1024  # inclou les imatges enganxades (base64)
# «contrasenya: xxx», «password = xxx», «pwd: xxx»... (no «contrasenya: (la té la Clara)»)
PATRON_CONTRASENA = re.compile(
    r'\b(password|passwd|pwd|pass|passphrase|contrase(?:ñ|n)a|contrasenya|clau|clave|secret|token)\b\s*[:=]\s*(\S+)',
    re.IGNORECASE)
PATRON_MARCADOR = re.compile(r'^([(\[<*…\-–—]|x+$|\*+$|\.+$|n/?a$)', re.IGNORECASE)


def texto_plano(html):
    texto = re.sub(r'<(br|/p|/li|/h[1-6]|/pre|/div|/tr)[^>]*>', '\n', html or '', flags=re.IGNORECASE)
    texto = re.sub(r'<[^>]+>', ' ', texto)
    return texto.replace('&nbsp;', ' ').replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&')


def contrasena_escrita(html):
    """Retorna el fragment sospitós si sembla que hi ha una contrasenya escrita, o None."""
    for m in PATRON_CONTRASENA.finditer(texto_plano(html)):
        if not PATRON_MARCADOR.match(m.group(2)):
            return m.group(0)[:60]
    return None


def crear_tablas_paginas():
    conexion = conectar_bd()
    conexion.executescript("""
        CREATE TABLE IF NOT EXISTS paginas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            categoria TEXT NOT NULL DEFAULT '',
            contenido TEXT NOT NULL DEFAULT '',
            creado TEXT NOT NULL DEFAULT (datetime('now')),
            creado_por TEXT NOT NULL,
            creado_por_id INTEGER,
            actualizado TEXT NOT NULL DEFAULT (datetime('now')),
            actualizado_por TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS paginas_versiones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pagina_id INTEGER NOT NULL REFERENCES paginas(id) ON DELETE CASCADE,
            titulo TEXT NOT NULL,
            categoria TEXT NOT NULL DEFAULT '',
            contenido TEXT NOT NULL DEFAULT '',
            fecha TEXT NOT NULL DEFAULT (datetime('now')),
            editado_por TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS paginas_versiones_pagina ON paginas_versiones(pagina_id);
        -- Fitxers adjunts d'una pàgina: un fitxer pujat (archivo, a DOCS_DIR) o un fitxer públic de la web (url, p. ex. /manuals/x.pdf)
        CREATE TABLE IF NOT EXISTS paginas_adjuntos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pagina_id INTEGER NOT NULL REFERENCES paginas(id) ON DELETE CASCADE,
            nombre TEXT NOT NULL,
            archivo TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            formato TEXT NOT NULL DEFAULT '',
            tamano INTEGER NOT NULL DEFAULT 0,
            subido_por TEXT NOT NULL DEFAULT '',
            subido_por_id INTEGER,
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS paginas_adjuntos_pagina ON paginas_adjuntos(pagina_id);
    """)
    conexion.commit()
    conexion.close()


crear_tablas_paginas()


def validar_pagina(datos):
    titulo = str(datos.get('titulo', '') or '').strip()
    categoria = str(datos.get('categoria', '') or '').strip()
    contenido = str(datos.get('contenido', '') or '')
    if not titulo:
        return None, "Pon un título a la página"
    # La categoria és la carpeta; pot ser una ruta de subcarpetes: «Serveis / Pelagia»
    categoria = ' / '.join(p.strip() for p in categoria.split('/') if p.strip())
    if len(titulo) > 200 or len(categoria) > 200:
        return None, "Algún campo es demasiado largo"
    if len(contenido.encode('utf-8')) > MAX_PAGINA_BYTES:
        return None, "La página es demasiado grande (máximo 8 MB, imágenes incluidas)"
    if contrasena_escrita(titulo + '\n' + contenido):
        return None, "Parece que hay una contraseña escrita. No se guardan contraseñas en la web: indica dónde se guarda"
    return (titulo, categoria, contenido), None


def nombre_sesion():
    return session.get('nombre') or ADMIN_USER or ''


def puede_borrar_pagina(fila):
    return bool(session.get('es_admin')) or fila['creado_por_id'] == session.get('usuario_id')


@app.route('/api/paginas', methods=['GET', 'POST'])
@requiere_login
def gestionar_paginas():
    conexion = conectar_bd()
    if request.method == 'POST':
        valores, error = validar_pagina(request.get_json(silent=True) or {})
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        nombre = nombre_sesion()
        cursor = conexion.execute(
            'INSERT INTO paginas (titulo, categoria, contenido, creado_por, creado_por_id, actualizado_por) VALUES (?, ?, ?, ?, ?, ?)',
            valores + (nombre, session.get('usuario_id'), nombre))
        conexion.execute('INSERT INTO paginas_versiones (pagina_id, titulo, categoria, contenido, editado_por) VALUES (?, ?, ?, ?, ?)',
                         (cursor.lastrowid,) + valores + (nombre,))
        conexion.commit()
        conexion.close()
        return jsonify({"id": cursor.lastrowid}), 201
    # Llista (amb el text pla per poder cercar dins de les pàgines, sense les imatges)
    filas = conexion.execute('SELECT * FROM paginas ORDER BY categoria, titulo').fetchall()
    adjuntos, primero = {}, {}
    for a in conexion.execute('SELECT id, pagina_id, formato, nombre, url FROM paginas_adjuntos ORDER BY id'):
        adjuntos.setdefault(a['pagina_id'], []).append(a['formato'])
        primero.setdefault(a['pagina_id'], {'nombre': a['nombre'], 'href': a['url'] or f"/api/paginas/{a['pagina_id']}/adjuntos/{a['id']}"})
    conexion.close()
    return jsonify([{
        'id': f['id'], 'titulo': f['titulo'], 'categoria': f['categoria'],
        'creado': f['creado'], 'creado_por': f['creado_por'],
        'actualizado': f['actualizado'], 'actualizado_por': f['actualizado_por'],
        'texto': re.sub(r'\s+', ' ', texto_plano(f['contenido']))[:5000],
        'adjuntos': adjuntos.get(f['id'], []),
        'adjunto': primero.get(f['id']),
    } for f in filas])


@app.route('/api/paginas/<int:id>', methods=['GET', 'PUT', 'DELETE'])
@requiere_login
def pagina(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM paginas WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if request.method == 'GET':
        versiones = [dict(v) for v in conexion.execute(
            'SELECT id, fecha, editado_por FROM paginas_versiones WHERE pagina_id = ? ORDER BY id DESC', (id,))]
        adjuntos = [adjunto_json(a, fila) for a in conexion.execute('SELECT * FROM paginas_adjuntos WHERE pagina_id = ? ORDER BY id', (id,))]
        conexion.close()
        return jsonify({**dict(fila), 'versiones': versiones, 'adjuntos': adjuntos, 'puede_borrar': puede_borrar_pagina(fila)})
    if request.method == 'DELETE':
        if not puede_borrar_pagina(fila):
            conexion.close()
            return jsonify({"error": "Solo puede borrarla quien la creó o un administrador"}), 403
        archivos = [a['archivo'] for a in conexion.execute('SELECT archivo FROM paginas_adjuntos WHERE pagina_id = ?', (id,)) if a['archivo']]
        conexion.execute('DELETE FROM paginas_adjuntos WHERE pagina_id = ?', (id,))
        conexion.execute('DELETE FROM paginas_versiones WHERE pagina_id = ?', (id,))
        for archivo in archivos:
            borrar_archivo_doc(archivo)
        conexion.execute('DELETE FROM paginas WHERE id = ?', (id,))
        conexion.commit()
        conexion.close()
        return '', 204
    # Editar: tothom del personal pot editar (com una wiki); queda registrat qui i quan
    valores, error = validar_pagina(request.get_json(silent=True) or {})
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    if valores == (fila['titulo'], fila['categoria'], fila['contenido']):
        conexion.close()
        return jsonify({"id": id, "sin_cambios": True})
    nombre = nombre_sesion()
    conexion.execute("UPDATE paginas SET titulo = ?, categoria = ?, contenido = ?, actualizado = datetime('now'), actualizado_por = ? WHERE id = ?",
                     valores + (nombre, id))
    conexion.execute('INSERT INTO paginas_versiones (pagina_id, titulo, categoria, contenido, editado_por) VALUES (?, ?, ?, ?, ?)',
                     (id,) + valores + (nombre,))
    conexion.commit()
    conexion.close()
    return jsonify({"id": id})


def borrar_archivo_doc(archivo):
    try:
        os.remove(os.path.join(DOCS_DIR, archivo))
    except FileNotFoundError:
        pass


def adjunto_json(a, pagina):
    return {
        'id': a['id'], 'nombre': a['nombre'], 'formato': a['formato'], 'tamano': a['tamano'],
        'subido_por': a['subido_por'], 'creado': a['creado'],
        # Fitxer públic de la web (manuals) o el nostre enllaç protegit
        'href': a['url'] or f"/api/paginas/{a['pagina_id']}/adjuntos/{a['id']}",
        'en_linea': (a['formato'] or '').lower() in ('pdf', 'jpg', 'jpeg', 'png', 'txt'),
        'puede_borrar': bool(session.get('es_admin')) or a['subido_por_id'] == session.get('usuario_id')
                        or pagina['creado_por_id'] == session.get('usuario_id'),
    }


def tocar_pagina(conexion, id):
    """Afegir o treure un adjunt també compta com a modificació (qui i quan)."""
    conexion.execute("UPDATE paginas SET actualizado = datetime('now'), actualizado_por = ? WHERE id = ?", (nombre_sesion(), id))


@app.route('/api/paginas/<int:id>/adjuntos', methods=['POST'])
@requiere_login
def subir_adjunto(id):
    conexion = conectar_bd()
    pagina_fila = conexion.execute('SELECT * FROM paginas WHERE id = ?', (id,)).fetchone()
    if not pagina_fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    fichero = request.files.get('archivo')
    extension = fichero.filename.rsplit('.', 1)[-1].lower() if fichero and '.' in fichero.filename else ''
    error = None
    if not fichero:
        error = "No se ha recibido ningún archivo"
    elif extension not in EXTENSIONES_DOC:
        error = "Tipo de archivo no permitido"
    if error:
        conexion.close()
        return jsonify({"error": error}), 400
    nombre = f'{uuid.uuid4().hex}.{extension}'
    ruta = os.path.join(DOCS_DIR, nombre)
    fichero.save(ruta)
    original = os.path.basename(fichero.filename.replace('\\', '/'))[:200] or nombre
    # El text del PDF, perquè la cerca el trobi
    texto = texto_de_pdf(ruta) if extension == 'pdf' else ''
    cursor = conexion.execute(
        'INSERT INTO paginas_adjuntos (pagina_id, nombre, archivo, formato, tamano, subido_por, subido_por_id, texto) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (id, original, nombre, EXTENSIONES_DOC[extension], os.path.getsize(ruta), nombre_sesion(), session.get('usuario_id'), texto))
    tocar_pagina(conexion, id)
    conexion.commit()
    fila = conexion.execute('SELECT * FROM paginas_adjuntos WHERE id = ?', (cursor.lastrowid,)).fetchone()
    conexion.close()
    return jsonify(adjunto_json(fila, pagina_fila)), 201


@app.route('/api/paginas/<int:id>/adjuntos/<int:aid>', methods=['GET', 'DELETE'])
@requiere_login
def adjunto(id, aid):
    conexion = conectar_bd()
    a = conexion.execute('SELECT * FROM paginas_adjuntos WHERE id = ? AND pagina_id = ?', (aid, id)).fetchone()
    pagina_fila = conexion.execute('SELECT * FROM paginas WHERE id = ?', (id,)).fetchone()
    if not a or not pagina_fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if request.method == 'DELETE':
        if not adjunto_json(a, pagina_fila)['puede_borrar']:
            conexion.close()
            return jsonify({"error": "Solo puede quitarlo quien lo subió, quien creó la página o un administrador"}), 403
        conexion.execute('DELETE FROM paginas_adjuntos WHERE id = ?', (aid,))
        tocar_pagina(conexion, id)
        conexion.commit()
        conexion.close()
        if a['archivo']:
            borrar_archivo_doc(a['archivo'])
        return '', 204
    conexion.close()
    if a['url']:
        return redirect(a['url'])
    extension = a['archivo'].rsplit('.', 1)[-1]
    respuesta = send_from_directory(DOCS_DIR, a['archivo'], download_name=a['nombre'],
                                    as_attachment=extension not in EXTENSIONES_EN_LINEA, max_age=0)
    respuesta.headers['X-Content-Type-Options'] = 'nosniff'
    return respuesta


@app.route('/api/paginas/<int:id>/versiones/<int:vid>', methods=['GET'])
@requiere_login
def version_pagina(id, vid):
    conexion = conectar_bd()
    v = conexion.execute('SELECT * FROM paginas_versiones WHERE id = ? AND pagina_id = ?', (vid, id)).fetchone()
    conexion.close()
    if not v:
        return jsonify({"error": "No existe"}), 404
    return jsonify(dict(v))


# ---------------------------------------------------------------------------
# ACTES DE REUNIÓ
# Actes de les reunions (d'un projecte o del departament). Cada acta té un text (amb una
# plantilla: ordre del dia, desenvolupament, acords), els assistents, les tasques que en
# surten i, si es vol, la gravació de la reunió. L'àudio es puja a trossos mentre es grava
# (si es talla la connexió no es perd el que ja s'ha pujat) i és temporal: s'esborra
# DIAS_AUDIO_TRAS_APROBAR dies després d'aprovar l'acta. No s'envia res a serveis de fora
# (la transcripció automàtica queda pendent d'un ordinador amb prou potència).
# Els àudios no entren a les còpies de seguretat (copia-seguridad.sh només copia la base de
# dades, les fotos, l'equip i els documents).
# ---------------------------------------------------------------------------
AUDIO_DIR = os.path.join(os.path.dirname(DB_PATH), 'actas_audio')
MAX_AUDIO_BYTES = 400 * 1024 * 1024      # unes 8 hores gravant des de la web; una gravació llarga del mòbil
MAX_TROZO_BYTES = 4 * 1024 * 1024
MIN_DISCO_LIBRE = 800 * 1024 * 1024      # no s'omple el disc del servidor
DIAS_AUDIO_TRAS_APROBAR = 30
MAX_ACTA_BYTES = 4 * 1024 * 1024
ESTADOS_ACTA = ('esborrany', 'aprovada')
# Format de l'àudio: extensió del fitxer i tipus amb què es torna a servir
FORMATOS_AUDIO = {'webm': 'audio/webm', 'ogg': 'audio/ogg', 'oga': 'audio/ogg', 'opus': 'audio/ogg',
                  'm4a': 'audio/mp4', 'mp4': 'audio/mp4', 'aac': 'audio/aac', 'mp3': 'audio/mpeg',
                  'wav': 'audio/wav', '3gp': 'audio/3gpp', 'amr': 'audio/amr'}
MIME_A_EXTENSION = {'audio/webm': 'webm', 'audio/ogg': 'ogg', 'audio/mp4': 'm4a', 'audio/x-m4a': 'm4a',
                    'audio/aac': 'aac', 'audio/mpeg': 'mp3', 'audio/mp3': 'mp3', 'audio/wav': 'wav',
                    'audio/x-wav': 'wav', 'audio/wave': 'wav', 'audio/3gpp': '3gp', 'audio/amr': 'amr',
                    'video/webm': 'webm', 'video/mp4': 'm4a'}


def crear_tablas_actas():
    conexion = conectar_bd()
    conexion.executescript("""
        CREATE TABLE IF NOT EXISTS actas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            fecha TEXT NOT NULL,
            hora TEXT NOT NULL DEFAULT '',
            lugar TEXT NOT NULL DEFAULT '',
            proyecto_id INTEGER REFERENCES proyectos(id) ON DELETE SET NULL,
            asistentes TEXT NOT NULL DEFAULT '[]',      -- ids d'usuaris de l'equip (JSON)
            otros_asistentes TEXT NOT NULL DEFAULT '',  -- la resta, escrits
            contenido TEXT NOT NULL DEFAULT '',
            tareas TEXT NOT NULL DEFAULT '[]',          -- [{texto, responsable, fecha, hecha}] (JSON)
            estado TEXT NOT NULL DEFAULT 'esborrany',
            aprobada_en TEXT,
            creado TEXT NOT NULL DEFAULT (datetime('now')),
            creado_por TEXT NOT NULL DEFAULT '',
            creado_por_id INTEGER,
            actualizado TEXT NOT NULL DEFAULT (datetime('now')),
            actualizado_por TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS actas_audios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            acta_id INTEGER NOT NULL REFERENCES actas(id) ON DELETE CASCADE,
            archivo TEXT NOT NULL,
            nombre TEXT NOT NULL DEFAULT '',
            formato TEXT NOT NULL DEFAULT '',
            bytes INTEGER NOT NULL DEFAULT 0,
            trozos INTEGER NOT NULL DEFAULT 0,
            duracion INTEGER NOT NULL DEFAULT 0,       -- segons (el que diu el navegador)
            completo INTEGER NOT NULL DEFAULT 0,
            avisados INTEGER NOT NULL DEFAULT 0,       -- qui grava confirma que els assistents ho saben
            creado TEXT NOT NULL DEFAULT (datetime('now')),
            creado_por TEXT NOT NULL DEFAULT '',
            creado_por_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS actas_audios_acta ON actas_audios(acta_id);
    """)
    conexion.commit()
    conexion.close()
    os.makedirs(AUDIO_DIR, exist_ok=True)


crear_tablas_actas()


def borrar_archivo_audio(archivo):
    if not archivo:
        return
    try:
        os.remove(os.path.join(AUDIO_DIR, archivo))
    except FileNotFoundError:
        pass


def limpiar_audios_caducados(conexion):
    """Esborra l'àudio de les actes aprovades fa més de DIAS_AUDIO_TRAS_APROBAR dies."""
    filas = conexion.execute(
        "SELECT au.id, au.archivo, au.transcripcion_estado FROM actas_audios au JOIN actas a ON a.id = au.acta_id "
        "WHERE au.archivo != '' AND a.estado = 'aprovada' AND a.aprobada_en IS NOT NULL AND a.aprobada_en <= datetime('now', ?)",
        (f'-{DIAS_AUDIO_TRAS_APROBAR} days',)).fetchall()
    for f in filas:
        borrar_archivo_audio(f['archivo'])
        if f['transcripcion_estado'] == 'feta':
            # La transcripció es queda (és text); només s'esborra l'àudio
            conexion.execute("UPDATE actas_audios SET archivo = '', bytes = 0 WHERE id = ?", (f['id'],))
        else:
            conexion.execute('DELETE FROM actas_audios WHERE id = ?', (f['id'],))
    if filas:
        conexion.commit()


def puede_borrar_acta(fila):
    return bool(session.get('es_admin')) or (fila['creado_por_id'] is not None and fila['creado_por_id'] == session.get('usuario_id'))


def audio_json(fila):
    d = dict(fila)
    d['audio_borrado'] = not d.pop('archivo', None)
    # El text de la transcripció i l'esborrany van a part (poden ser llargs)
    d['tiene_borrador'] = bool(d.pop('borrador', ''))
    d['tiene_transcripcion'] = bool(d.pop('transcripcion', ''))
    d['enlace'] = f"/api/actas/audios/{d['id']}"
    d['puede_borrar'] = bool(session.get('es_admin')) or (d['creado_por_id'] is not None and d['creado_por_id'] == session.get('usuario_id'))
    return d


def acta_json(conexion, fila, completa=True):
    d = dict(fila)
    for c in ('asistentes', 'tareas'):
        try:
            d[c] = json_lib.loads(d[c] or '[]')
        except ValueError:
            d[c] = []
    d['puede_borrar'] = puede_borrar_acta(fila)
    audios = conexion.execute('SELECT * FROM actas_audios WHERE acta_id = ? ORDER BY id', (fila['id'],)).fetchall()
    d['n_audios'] = len(audios)
    d['tareas_pendientes'] = sum(1 for t in d['tareas'] if not t.get('hecha'))
    if d['estado'] == 'aprovada' and d['aprobada_en'] and any(a['archivo'] for a in audios):
        d['audio_se_borra'] = conexion.execute('SELECT date(?, ?)', (d['aprobada_en'], f'+{DIAS_AUDIO_TRAS_APROBAR} days')).fetchone()[0]
    if completa:
        d['audios'] = [audio_json(a) for a in audios]
    else:
        d.pop('contenido', None)
    return d


def validar_acta(conexion, datos):
    titulo = str(datos.get('titulo', '') or '').strip()
    if not titulo:
        return None, "Pon un título al acta"
    fecha = fecha_valida(str(datos.get('fecha', '') or ''))
    if not fecha:
        return None, "Fecha no válida"
    hora = hora_valida(datos.get('hora'))
    if hora is None:
        return None, "Hora no válida (HH:MM)"
    lugar = str(datos.get('lugar', '') or '').strip()
    otros = str(datos.get('otros_asistentes', '') or '').strip()
    contenido = str(datos.get('contenido', '') or '')
    if len(titulo) > 200 or len(lugar) > 200 or len(otros) > 2000:
        return None, "Algún campo es demasiado largo"
    if len(contenido.encode('utf-8')) > MAX_ACTA_BYTES:
        return None, "El acta es demasiado grande (máximo 4 MB, imágenes incluidas)"
    if contrasena_escrita(titulo + '\n' + contenido):
        return None, "Parece que hay una contraseña escrita. No se guardan contraseñas en la web: indica dónde se guarda"
    proyecto_id = datos.get('proyecto_id')
    if proyecto_id in ('', None):
        proyecto_id = None
    else:
        try:
            proyecto_id = int(proyecto_id)
        except (TypeError, ValueError):
            return None, "Proyecto no válido"
        if not conexion.execute('SELECT 1 FROM proyectos WHERE id = ?', (proyecto_id,)).fetchone():
            return None, "Proyecto no válido"
    validos = {u['id'] for u in conexion.execute('SELECT id FROM usuarios')}
    asistentes = []
    for a in datos.get('asistentes') or []:
        try:
            a = int(a)
        except (TypeError, ValueError):
            continue
        if a in validos and a not in asistentes:
            asistentes.append(a)
    tareas = []
    for t in (datos.get('tareas') or [])[:200]:
        if not isinstance(t, dict):
            continue
        texto = str(t.get('texto', '') or '').strip()[:500]
        if not texto:
            continue
        fecha_t = str(t.get('fecha', '') or '')
        tareas.append({'texto': texto, 'responsable': str(t.get('responsable', '') or '').strip()[:300],
                       'fecha': fecha_t if fecha_valida(fecha_t) else '', 'hecha': bool(t.get('hecha'))})
    estado = datos.get('estado', 'esborrany')
    if estado not in ESTADOS_ACTA:
        return None, "Datos incorrectos"
    idioma = datos.get('idioma', '') or ''
    if idioma not in ('', 'es', 'ca', 'en'):
        return None, "Datos incorrectos"
    return {'titulo': titulo, 'fecha': fecha.isoformat(), 'hora': hora, 'lugar': lugar, 'proyecto_id': proyecto_id, 'idioma': idioma,
            'asistentes': json_lib.dumps(asistentes), 'otros_asistentes': otros, 'contenido': contenido,
            'tareas': json_lib.dumps(tareas, ensure_ascii=False), 'estado': estado}, None


@app.route('/api/actas', methods=['GET', 'POST'])
@requiere_login
def gestionar_actas():
    conexion = conectar_bd()
    if request.method == 'POST':
        valores, error = validar_acta(conexion, request.get_json(silent=True) or {})
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        nombre = nombre_sesion()
        valores['aprobada_en'] = None
        columnas = list(valores) + ['creado_por', 'creado_por_id', 'actualizado_por']
        cursor = conexion.execute(
            f"INSERT INTO actas ({', '.join(columnas)}) VALUES ({', '.join('?' * len(columnas))})",
            list(valores.values()) + [nombre, session.get('usuario_id'), nombre])
        if valores['estado'] == 'aprovada':
            conexion.execute("UPDATE actas SET aprobada_en = datetime('now') WHERE id = ?", (cursor.lastrowid,))
        conexion.commit()
        fila = conexion.execute('SELECT * FROM actas WHERE id = ?', (cursor.lastrowid,)).fetchone()
        respuesta = acta_json(conexion, fila)
        conexion.close()
        return jsonify(respuesta), 201
    limpiar_audios_caducados(conexion)
    actas = [acta_json(conexion, f, completa=False)
             for f in conexion.execute('SELECT * FROM actas ORDER BY fecha DESC, hora DESC, id DESC')]
    proyectos = [dict(p) for p in conexion.execute('SELECT id, titulo FROM proyectos ORDER BY titulo')]
    usuarios = [dict(u) for u in conexion.execute('SELECT id, nombre, plantilla FROM usuarios WHERE activo = 1 ORDER BY nombre')]
    conexion.close()
    return jsonify({'actas': actas, 'proyectos': proyectos, 'usuarios': usuarios,
                    'dias_audio': DIAS_AUDIO_TRAS_APROBAR})


@app.route('/api/actas/<int:id>', methods=['GET', 'PUT', 'DELETE'])
@requiere_login
def acta(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM actas WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if request.method == 'DELETE':
        if not puede_borrar_acta(fila):
            conexion.close()
            return jsonify({"error": "Solo puede borrarlo quien lo creó o un administrador"}), 403
        for a in conexion.execute('SELECT archivo FROM actas_audios WHERE acta_id = ?', (id,)).fetchall():
            borrar_archivo_audio(a['archivo'])
        conexion.execute('DELETE FROM actas_audios WHERE acta_id = ?', (id,))
        conexion.execute('DELETE FROM actas WHERE id = ?', (id,))
        conexion.commit()
        conexion.close()
        return jsonify({"ok": True})
    if request.method == 'PUT':
        valores, error = validar_acta(conexion, request.get_json(silent=True) or {})
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        # La data d'aprovació compta des que s'aprova (per esborrar l'àudio més endavant)
        if valores['estado'] == 'aprovada':
            valores['aprobada_en'] = fila['aprobada_en'] if fila['estado'] == 'aprovada' else None
        else:
            valores['aprobada_en'] = None
        conexion.execute(
            f"UPDATE actas SET {', '.join(c + ' = ?' for c in valores)}, actualizado = datetime('now'), actualizado_por = ? WHERE id = ?",
            list(valores.values()) + [nombre_sesion(), id])
        if valores['estado'] == 'aprovada' and not valores['aprobada_en']:
            conexion.execute("UPDATE actas SET aprobada_en = datetime('now') WHERE id = ?", (id,))
        conexion.commit()
        fila = conexion.execute('SELECT * FROM actas WHERE id = ?', (id,)).fetchone()
    respuesta = acta_json(conexion, fila)
    conexion.close()
    return jsonify(respuesta)


def disco_lleno():
    try:
        return shutil.disk_usage(AUDIO_DIR).free < MIN_DISCO_LIBRE
    except OSError:
        return False


@app.route('/api/actas/<int:id>/audios', methods=['POST'])
@requiere_login
def empezar_audio(id):
    """Comença un àudio (gravació des de la web o un fitxer que es puja): després s'hi envien els trossos."""
    datos = request.get_json(silent=True) or {}
    conexion = conectar_bd()
    if not conexion.execute('SELECT 1 FROM actas WHERE id = ?', (id,)).fetchone():
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if disco_lleno():
        conexion.close()
        return jsonify({"error": "No queda espacio en el servidor para más audio"}), 507
    nombre = str(datos.get('nombre', '') or '').strip()[:200]
    tipo = str(datos.get('tipo', '') or '').split(';')[0].strip().lower()
    extension = MIME_A_EXTENSION.get(tipo)
    if not extension and '.' in nombre:
        extension = nombre.rsplit('.', 1)[-1].lower()
    if extension not in FORMATOS_AUDIO:
        conexion.close()
        return jsonify({"error": "Formato de audio no admitido"}), 400
    archivo = f'{uuid.uuid4().hex}.{extension}'
    open(os.path.join(AUDIO_DIR, archivo), 'wb').close()
    cursor = conexion.execute(
        'INSERT INTO actas_audios (acta_id, archivo, nombre, formato, avisados, creado_por, creado_por_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (id, archivo, nombre, extension, 1 if datos.get('avisados') else 0, nombre_sesion(), session.get('usuario_id')))
    conexion.commit()
    fila = conexion.execute('SELECT * FROM actas_audios WHERE id = ?', (cursor.lastrowid,)).fetchone()
    conexion.close()
    return jsonify(audio_json(fila)), 201


def audio_propio(conexion, aid):
    fila = conexion.execute('SELECT * FROM actas_audios WHERE id = ?', (aid,)).fetchone()
    if not fila:
        return None, (jsonify({"error": "No existe"}), 404)
    if not session.get('es_admin') and fila['creado_por_id'] != session.get('usuario_id'):
        return None, (jsonify({"error": "Solo puede hacerlo quien lo grabó o un administrador"}), 403)
    return fila, None


@app.route('/api/actas/audios/<int:aid>/trozo', methods=['POST'])
@requiere_login
def trozo_audio(aid):
    """Afegeix un tros a l'àudio. Van numerats (n = 0, 1, 2...): si un tros arriba repetit
    (el navegador el torna a enviar perquè no li ha arribat la resposta) no s'hi torna a afegir."""
    try:
        n = int(request.args.get('n', ''))
    except ValueError:
        return jsonify({"error": "Datos incorrectos"}), 400
    datos = request.get_data(cache=False)
    if not datos or len(datos) > MAX_TROZO_BYTES:
        return jsonify({"error": "Datos incorrectos"}), 400
    conexion = conectar_bd()
    fila, error = audio_propio(conexion, aid)
    if error:
        conexion.close()
        return error
    if fila['completo']:
        conexion.close()
        return jsonify({"error": "Esta grabación ya está terminada"}), 409
    if n < fila['trozos']:
        conexion.close()
        return jsonify({"trozos": fila['trozos'], "bytes": fila['bytes']})  # ja hi era
    if n > fila['trozos']:
        conexion.close()
        return jsonify({"error": "Falta un trozo anterior", "trozos": fila['trozos']}), 409
    if fila['bytes'] + len(datos) > MAX_AUDIO_BYTES:
        conexion.close()
        return jsonify({"error": "La grabación es demasiado larga"}), 413
    if disco_lleno():
        conexion.close()
        return jsonify({"error": "No queda espacio en el servidor para más audio"}), 507
    with open(os.path.join(AUDIO_DIR, fila['archivo']), 'ab') as f:
        f.write(datos)
    conexion.execute('UPDATE actas_audios SET trozos = trozos + 1, bytes = bytes + ? WHERE id = ?', (len(datos), aid))
    conexion.commit()
    conexion.close()
    return jsonify({"trozos": fila['trozos'] + 1, "bytes": fila['bytes'] + len(datos)})


@app.route('/api/actas/audios/<int:aid>', methods=['GET', 'PUT', 'DELETE'])
@requiere_login
def audio_acta(aid):
    conexion = conectar_bd()
    if request.method == 'GET':
        fila = conexion.execute('SELECT archivo, nombre, formato FROM actas_audios WHERE id = ?', (aid,)).fetchone()
        conexion.close()
        if not fila or not fila['archivo']:
            return jsonify({"error": "No existe"}), 404
        respuesta = send_from_directory(AUDIO_DIR, fila['archivo'], mimetype=FORMATOS_AUDIO.get(fila['formato']),
                                        download_name=fila['nombre'] or fila['archivo'], max_age=0, conditional=True)
        respuesta.headers['Cache-Control'] = 'private, no-cache'
        respuesta.headers['X-Content-Type-Options'] = 'nosniff'
        return respuesta
    fila, error = audio_propio(conexion, aid)
    if error:
        conexion.close()
        return error
    if request.method == 'DELETE':
        borrar_archivo_audio(fila['archivo'])
        conexion.execute('DELETE FROM actas_audios WHERE id = ?', (aid,))
        conexion.commit()
        conexion.close()
        return jsonify({"ok": True})
    # PUT: s'ha acabat de gravar o de pujar (i quant dura)
    datos = request.get_json(silent=True) or {}
    try:
        duracion = max(0, min(24 * 3600, int(datos.get('duracion') or 0)))
    except (TypeError, ValueError):
        duracion = 0
    if not fila['bytes']:
        borrar_archivo_audio(fila['archivo'])
        conexion.execute('DELETE FROM actas_audios WHERE id = ?', (aid,))
        conexion.commit()
        conexion.close()
        return jsonify({"error": "La grabación está vacía"}), 400
    conexion.execute("UPDATE actas_audios SET completo = 1, duracion = ?, transcripcion_estado = 'pendent' WHERE id = ?",
                     (duracion or fila['duracion'], aid))
    conexion.commit()
    fila = conexion.execute('SELECT * FROM actas_audios WHERE id = ?', (aid,)).fetchone()
    conexion.close()
    return jsonify(audio_json(fila))


# ---------------------------------------------------------------------------
# TRANSCRIPCIÓ DE LES GRAVACIONS (amb un ordinador del SIO, no amb serveis de fora)
# Un ordinador amb prou potència (el portàtil del Raül Ferrando) té instal·lat el programa
# deploy/transcripcio/: cada pocs minuts pregunta aquí si hi ha gravacions pendents, les
# baixa, les transcriu (Whisper), separa qui parla i en fa un esborrany d'acta (model local),
# i hi torna a pujar el resultat. S'identifica amb una clau que genera un administrador a la
# intranet (aquí només se'n guarda el hash).
# Estats d'un àudio: '' (no cal) → 'pendent' → 'processant' → 'feta' (o 'error').
# ---------------------------------------------------------------------------
MINUTOS_REINTENTO_TRANSCRIPCION = 15  # l'ordinador avisa cada 2 min; si calla (s'ha apagat), es torna a oferir


def crear_tablas_transcripcion():
    conexion = conectar_bd()
    columnas = {c['name'] for c in conexion.execute('PRAGMA table_info(actas_audios)')}
    for columna, tipo in (('transcripcion_estado', "TEXT NOT NULL DEFAULT ''"), ('transcripcion', "TEXT NOT NULL DEFAULT ''"),
                          ('borrador', "TEXT NOT NULL DEFAULT ''"), ('transcripcion_error', "TEXT NOT NULL DEFAULT ''"),
                          ('transcripcion_inicio', 'TEXT'), ('transcripcion_fin', 'TEXT'),
                          ('transcripcion_progreso', "TEXT NOT NULL DEFAULT ''")):
        if columna not in columnas:
            conexion.execute(f'ALTER TABLE actas_audios ADD COLUMN {columna} {tipo}')
    # Idioma de la reunió: 'es', 'ca', 'en' o '' (barrejat / no se sap)
    if 'idioma' not in {c['name'] for c in conexion.execute('PRAGMA table_info(actas)')}:
        conexion.execute("ALTER TABLE actas ADD COLUMN idioma TEXT NOT NULL DEFAULT ''")
    conexion.commit()
    conexion.close()


crear_tablas_transcripcion()


def ajuste(conexion, clave, defecto=''):
    fila = conexion.execute('SELECT valor FROM ajustes WHERE clave = ?', (clave,)).fetchone()
    return fila['valor'] if fila else defecto


def poner_ajuste(conexion, clave, valor):
    conexion.execute('INSERT OR REPLACE INTO ajustes (clave, valor) VALUES (?, ?)', (clave, valor))


def requiere_transcriptor(vista):
    """L'ordinador de transcripció s'identifica amb la seva clau (capçalera Authorization: Bearer ...)."""
    @wraps(vista)
    def envoltorio(*args, **kwargs):
        clave = request.headers.get('Authorization', '')
        clave = clave[7:].strip() if clave.startswith('Bearer ') else ''
        conexion = conectar_bd()
        guardada = ajuste(conexion, 'transcripcion_clave_hash')
        conexion.close()
        if not clave or not guardada or not hmac.compare_digest(hashlib.sha256(clave.encode()).hexdigest(), guardada):
            return jsonify({"error": "Clave no válida"}), 401
        return vista(*args, **kwargs)
    return envoltorio


def estado_transcriptor(conexion):
    return {'configurado': bool(ajuste(conexion, 'transcripcion_clave_hash')),
            'visto': ajuste(conexion, 'transcripcion_visto') or None,
            'maquina': ajuste(conexion, 'transcripcion_maquina'),
            'clave_creada': ajuste(conexion, 'transcripcion_clave_creada') or None}


@app.route('/api/transcripcion/clave', methods=['POST'])
@requiere_admin
def nueva_clave_transcripcion():
    """Genera una clau nova per a l'ordinador de transcripció (es mostra només ara)."""
    clave = 'sio-' + secrets.token_urlsafe(32)
    conexion = conectar_bd()
    poner_ajuste(conexion, 'transcripcion_clave_hash', hashlib.sha256(clave.encode()).hexdigest())
    poner_ajuste(conexion, 'transcripcion_clave_creada', time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()))
    conexion.commit()
    conexion.close()
    return jsonify({'clave': clave})


@app.route('/api/transcripcion/estado', methods=['GET'])
@requiere_login
def ver_estado_transcriptor():
    conexion = conectar_bd()
    respuesta = estado_transcriptor(conexion)
    respuesta['pendientes'] = conexion.execute(
        "SELECT COUNT(*) FROM actas_audios WHERE transcripcion_estado IN ('pendent', 'processant')").fetchone()[0]
    conexion.close()
    return jsonify(respuesta)


@app.route('/api/actas/audios/<int:aid>/transcribir', methods=['POST'])
@requiere_login
def pedir_transcripcion(aid):
    """Tornar a demanar la transcripció d'un àudio (p. ex. si va fallar)."""
    conexion = conectar_bd()
    fila = conexion.execute('SELECT id, completo FROM actas_audios WHERE id = ?', (aid,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    conexion.execute("UPDATE actas_audios SET transcripcion_estado = 'pendent', transcripcion_error = '', "
                     "transcripcion_progreso = '', transcripcion_inicio = NULL WHERE id = ?", (aid,))
    conexion.commit()
    conexion.close()
    return jsonify({"ok": True})


@app.route('/api/actas/audios/<int:aid>/transcripcion', methods=['GET', 'PUT'])
@requiere_login
def transcripcion_audio(aid):
    """La transcripció d'un àudio. PUT: posar nom a les veus (p. ex. «Veu 1» → «Nina Hoareau»)."""
    conexion = conectar_bd()
    fila = conexion.execute('SELECT transcripcion, borrador FROM actas_audios WHERE id = ?', (aid,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    try:
        datos = json_lib.loads(fila['transcripcion'] or '{}')
    except ValueError:
        datos = {}
    if request.method == 'PUT':
        nombres = (request.get_json(silent=True) or {}).get('hablantes') or {}
        if not isinstance(nombres, dict):
            conexion.close()
            return jsonify({"error": "Datos incorrectos"}), 400
        datos['hablantes'] = {str(k)[:40]: str(v or '').strip()[:100] for k, v in list(nombres.items())[:30]}
        conexion.execute('UPDATE actas_audios SET transcripcion = ? WHERE id = ?', (json_lib.dumps(datos, ensure_ascii=False), aid))
        conexion.commit()
    conexion.close()
    return jsonify({'segmentos': datos.get('segmentos', []), 'hablantes': datos.get('hablantes', {}),
                    'idioma': datos.get('idioma', ''), 'borrador': fila['borrador']})


# ---------- Rutes de l'ordinador de transcripció ----------
@app.route('/api/transcripcion/pendientes', methods=['GET'])
@requiere_transcriptor
def transcripciones_pendientes():
    conexion = conectar_bd()
    poner_ajuste(conexion, 'transcripcion_visto', time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()))
    if request.headers.get('X-Maquina'):
        poner_ajuste(conexion, 'transcripcion_maquina', str(request.headers['X-Maquina'])[:100])
    conexion.commit()
    filas = conexion.execute(
        "SELECT au.id, au.formato, au.bytes, au.duracion, au.acta_id, a.titulo, a.fecha, a.asistentes, a.otros_asistentes, a.idioma, "
        "a.proyecto_id FROM actas_audios au JOIN actas a ON a.id = au.acta_id "
        "WHERE au.completo = 1 AND au.archivo != '' AND (au.transcripcion_estado = 'pendent' OR (au.transcripcion_estado = 'processant' "
        "AND (au.transcripcion_inicio IS NULL OR au.transcripcion_inicio <= datetime('now', ?)))) ORDER BY au.id",
        (f'-{MINUTOS_REINTENTO_TRANSCRIPCION} minutes',)).fetchall()
    nombres = {u['id']: u['nombre'] for u in conexion.execute('SELECT id, nombre FROM usuarios')}
    proyectos = {p['id']: p['titulo'] for p in conexion.execute('SELECT id, titulo FROM proyectos')}
    pendientes = []
    for f in filas:
        try:
            ids = json_lib.loads(f['asistentes'] or '[]')
        except ValueError:
            ids = []
        pendientes.append({'id': f['id'], 'formato': f['formato'], 'bytes': f['bytes'], 'duracion': f['duracion'],
                           'acta': {'id': f['acta_id'], 'titulo': f['titulo'], 'fecha': f['fecha'],
                                    'proyecto': proyectos.get(f['proyecto_id'], ''),
                                    'asistentes': [nombres[i] for i in ids if i in nombres],
                                    'otros_asistentes': f['otros_asistentes'], 'idioma': f['idioma']}})
    conexion.close()
    return jsonify(pendientes)


@app.route('/api/transcripcion/<int:aid>/audio', methods=['GET'])
@requiere_transcriptor
def audio_para_transcribir(aid):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT archivo, formato FROM actas_audios WHERE id = ?', (aid,)).fetchone()
    conexion.close()
    if not fila or not fila['archivo']:
        return jsonify({"error": "No existe"}), 404
    return send_from_directory(AUDIO_DIR, fila['archivo'], mimetype=FORMATOS_AUDIO.get(fila['formato']), max_age=0, conditional=True)


@app.route('/api/transcripcion/<int:aid>/estado', methods=['POST'])
@requiere_transcriptor
def avance_transcripcion(aid):
    """L'ordinador avisa que comença (o per on va: «transcrivint 40 %»...)."""
    datos = request.get_json(silent=True) or {}
    progreso = str(datos.get('progreso', '') or '')[:100]
    conexion = conectar_bd()
    # Mentre treballa, l'ordinador també compta com a «encès»
    poner_ajuste(conexion, 'transcripcion_visto', time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()))
    if datos.get('empezar'):
        conexion.execute("UPDATE actas_audios SET transcripcion_estado = 'processant', transcripcion_inicio = datetime('now'), "
                         "transcripcion_error = '', transcripcion_progreso = ? WHERE id = ?", (progreso, aid))
    else:
        conexion.execute("UPDATE actas_audios SET transcripcion_progreso = ?, transcripcion_inicio = datetime('now') "
                         "WHERE id = ? AND transcripcion_estado = 'processant'", (progreso, aid))
    conexion.commit()
    conexion.close()
    return jsonify({"ok": True})


@app.route('/api/transcripcion/<int:aid>/resultado', methods=['POST'])
@requiere_transcriptor
def resultado_transcripcion(aid):
    datos = request.get_json(silent=True) or {}
    conexion = conectar_bd()
    if not conexion.execute('SELECT 1 FROM actas_audios WHERE id = ?', (aid,)).fetchone():
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if datos.get('error'):
        conexion.execute("UPDATE actas_audios SET transcripcion_estado = 'error', transcripcion_error = ?, "
                         "transcripcion_fin = datetime('now') WHERE id = ?", (str(datos['error'])[:1000], aid))
    else:
        segmentos = []
        for s in (datos.get('segmentos') or [])[:20000]:
            try:
                seg = {'inicio': round(float(s.get('inicio', 0)), 2), 'fin': round(float(s.get('fin', 0)), 2),
                       'hablante': str(s.get('hablante', '') or '')[:40], 'texto': str(s.get('texto', '') or '')[:5000]}
                if s.get('original'):
                    seg['original'] = str(s['original'])[:5000]  # el que es va dir, abans de traduir-ho al català
                segmentos.append(seg)
            except (TypeError, ValueError, AttributeError):
                continue
        hablantes = datos.get('hablantes') if isinstance(datos.get('hablantes'), dict) else {}
        hablantes = {str(k)[:40]: str(v or '').strip()[:100] for k, v in list(hablantes.items())[:30]}
        transcripcion = json_lib.dumps({'segmentos': segmentos, 'hablantes': hablantes, 'idioma': str(datos.get('idioma', ''))[:10]},
                                       ensure_ascii=False)
        borrador = str(datos.get('borrador', '') or '')
        if len(transcripcion.encode()) + len(borrador.encode()) > 20 * 1024 * 1024:
            conexion.close()
            return jsonify({"error": "Demasiado grande"}), 413
        if datos.get('parcial'):
            # Ja hi ha la transcripció; l'esborrany de l'acta arribarà després
            conexion.execute("UPDATE actas_audios SET transcripcion = ?, transcripcion_progreso = ? WHERE id = ?",
                             (transcripcion, "escrivint l'esborrany", aid))
            conexion.commit()
            conexion.close()
            return jsonify({"ok": True})
        conexion.execute("UPDATE actas_audios SET transcripcion_estado = 'feta', transcripcion = ?, borrador = ?, "
                         "transcripcion_error = '', transcripcion_progreso = '', transcripcion_fin = datetime('now') WHERE id = ?",
                         (transcripcion, borrador, aid))
    conexion.commit()
    conexion.close()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# TEXT DELS ADJUNTS I INTRODUCCIÓ DE CADA CARPETA DE LA DOCUMENTACIÓ
# Del PDF de cada adjunt se'n guarda el text (pàgina per pàgina, separades per \f) perquè la
# cerca el trobi i porti directament a la pàgina del PDF. Cada carpeta (categoria) de la
# documentació pot tenir una introducció.
# ---------------------------------------------------------------------------
MAX_TEXTO_ADJUNTO = 3 * 1024 * 1024


def crear_tablas_documentacion():
    conexion = conectar_bd()
    columnas = {c['name'] for c in conexion.execute('PRAGMA table_info(paginas_adjuntos)')}
    if 'texto' not in columnas:
        conexion.execute("ALTER TABLE paginas_adjuntos ADD COLUMN texto TEXT NOT NULL DEFAULT ''")
    conexion.execute("""CREATE TABLE IF NOT EXISTS paginas_carpetas (
        nombre TEXT PRIMARY KEY,
        introduccion TEXT NOT NULL DEFAULT '',
        actualizado TEXT NOT NULL DEFAULT (datetime('now')),
        actualizado_por TEXT NOT NULL DEFAULT ''
    )""")
    conexion.commit()
    conexion.close()


crear_tablas_documentacion()


def texto_de_pdf(ruta):
    """Text d'un PDF, pàgina per pàgina (separades per \\f). Buit si no es pot llegir (p. ex. escanejat)."""
    try:
        from pypdf import PdfReader
        lector = PdfReader(ruta)
        paginas = []
        for p in lector.pages:
            try:
                paginas.append(re.sub(r'[ \t]+', ' ', p.extract_text() or '').strip())
            except Exception:
                paginas.append('')
        return '\f'.join(paginas)[:MAX_TEXTO_ADJUNTO]
    except Exception:
        return ''


@app.route('/api/paginas/carpetas', methods=['GET'])
@requiere_login
def carpetas_documentacion():
    conexion = conectar_bd()
    filas = conexion.execute('SELECT * FROM paginas_carpetas').fetchall()
    conexion.close()
    return jsonify({f['nombre']: {'introduccion': f['introduccion'], 'actualizado': f['actualizado'],
                                  'actualizado_por': f['actualizado_por']} for f in filas})


@app.route('/api/paginas/carpetas', methods=['DELETE'])
@requiere_login
def borrar_carpeta_documentacion():
    """Esborrar una carpeta: només si és buida (sense pàgines ni subcarpetes)."""
    nombre = ' / '.join(p.strip() for p in str((request.get_json(silent=True) or {}).get('nombre', '') or '').split('/') if p.strip())
    conexion = conectar_bd()
    ocupada = conexion.execute("SELECT 1 FROM paginas WHERE categoria = ? OR categoria LIKE ? LIMIT 1", (nombre, nombre + ' / %')).fetchone() \
        or conexion.execute("SELECT 1 FROM paginas_carpetas WHERE nombre LIKE ? LIMIT 1", (nombre + ' / %',)).fetchone()
    if ocupada:
        conexion.close()
        return jsonify({"error": "La carpeta no está vacía"}), 409
    conexion.execute('DELETE FROM paginas_carpetas WHERE nombre = ?', (nombre,))
    conexion.commit()
    conexion.close()
    return jsonify({"ok": True})


@app.route('/api/paginas/carpetas', methods=['PUT'])
@requiere_login
def guardar_carpeta_documentacion():
    datos = request.get_json(silent=True) or {}
    nombre = ' / '.join(p.strip() for p in str(datos.get('nombre', '') or '').split('/') if p.strip())
    introduccion = str(datos.get('introduccion', '') or '')
    if not nombre or len(nombre) > 200:
        return jsonify({"error": "Datos incorrectos"}), 400
    if len(introduccion.encode('utf-8')) > MAX_PAGINA_BYTES:
        return jsonify({"error": "La página es demasiado grande (máximo 8 MB, imágenes incluidas)"}), 400
    if contrasena_escrita(introduccion):
        return jsonify({"error": "Parece que hay una contraseña escrita. No se guardan contraseñas en la web: indica dónde se guarda"}), 400
    conexion = conectar_bd()
    conexion.execute("INSERT OR REPLACE INTO paginas_carpetas (nombre, introduccion, actualizado, actualizado_por) "
                     "VALUES (?, ?, datetime('now'), ?)", (nombre, introduccion, nombre_sesion()))
    conexion.commit()
    conexion.close()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# CERCA (barra de dalt de la web)
# Busca a la part pública (projectes, instruments, equip) i, amb sessió, també a la
# documentació interna (pàgines, carpetes i el text dels PDF adjunts), les actes i el diari.
# Els textos fixos de la web (serveis, notícies...) els busca el navegador.
# ---------------------------------------------------------------------------
def normalizar(texto):
    texto = unicodedata.normalize('NFKD', str(texto or '').lower())
    return ''.join(c for c in texto if not unicodedata.combining(c))


def coincide(palabras, *textos):
    tot = normalizar(' '.join(t or '' for t in textos))
    return all(p in tot for p in palabras)


def extracto(texto, palabras, largo=220):
    """Tros del text al voltant de la primera paraula trobada."""
    plano = re.sub(r'\s+', ' ', texto or '').strip()
    # Normalitzat lletra a lletra: així té la mateixa llargada que el text i les posicions coincideixen
    norm = ''.join((normalizar(c) or ' ')[:1] for c in plano)
    pos = min([i for i in (norm.find(p) for p in palabras) if i >= 0] or [0])
    inicio = max(0, pos - largo // 3)
    trozo = plano[inicio:inicio + largo]
    return ('…' if inicio else '') + trozo + ('…' if inicio + largo < len(plano) else '')


@app.route('/api/buscar', methods=['GET'])
def buscar():
    q = str(request.args.get('q', '') or '').strip()[:200]
    palabras = [p for p in normalizar(q).split() if len(p) >= 2][:8]
    if not palabras:
        return jsonify([])
    idioma = request.args.get('idioma', 'ca')
    sufijo = '' if idioma == 'ca' else f'_{idioma}' if idioma in ('es', 'en') else ''
    resultados = []
    conexion = conectar_bd()

    for p in conexion.execute('SELECT * FROM proyectos'):
        corta = p[f'descripcion_corta{sufijo}'] or p['descripcion_corta']
        ampliada = texto_plano(p[f'descripcion_ampliada{sufijo}'] or p['descripcion_ampliada'])
        if coincide(palabras, p['titulo'], corta, ampliada, p['investigador_principal'], p['pit'], p['categoria']):
            resultados.append({'tipo': 'proyecto', 'id': p['id'], 'titulo': p['titulo'],
                               'extracto': extracto(' '.join([corta or '', ampliada, p['investigador_principal'] or '', p['pit'] or '']), palabras),
                               'enlace': f"/proyectos?p={p['id']}"})

    for i in conexion.execute('SELECT * FROM instrumentos'):
        if coincide(palabras, i['nombre'], i['marca'], i['categoria'], i['subcategoria'], i['descripcion'],
                    texto_plano(i['parametros_tecnicos'])):
            resultados.append({'tipo': 'instrumento', 'id': i['id'], 'titulo': i['nombre'],
                               'extracto': extracto(' '.join([i['marca'] or '', i['descripcion'] or '', texto_plano(i['parametros_tecnicos'])]), palabras),
                               'enlace': f"/servicios/instrumentacion?i={i['grupo_id'] or i['id']}"})

    for e in conexion.execute('SELECT * FROM equipo WHERE visible = 1 ORDER BY orden'):
        cargo = e[f'cargo_{idioma}'] if f'cargo_{idioma}' in e.keys() and e[f'cargo_{idioma}'] else e['cargo_es']
        descripcion = e[f'descripcion_{idioma}'] if f'descripcion_{idioma}' in e.keys() and e[f'descripcion_{idioma}'] else e['descripcion_es']
        if coincide(palabras, e['nombre'], e['email'], cargo, descripcion):
            resultados.append({'tipo': 'equipo', 'id': e['id'], 'titulo': e['nombre'],
                               'extracto': ' · '.join(x for x in (cargo, e['email']) if x), 'enlace': '/equipo'})

    if session.get('autenticado'):
        adjuntos = {}
        for a in conexion.execute('SELECT id, pagina_id, nombre, url, formato, texto FROM paginas_adjuntos'):
            adjuntos.setdefault(a['pagina_id'], []).append(a)
        for pg in conexion.execute('SELECT id, titulo, categoria, contenido FROM paginas'):
            texto = texto_plano(pg['contenido'])
            if coincide(palabras, pg['titulo'], pg['categoria'], texto):
                resultados.append({'tipo': 'pagina', 'id': pg['id'], 'titulo': pg['titulo'], 'carpeta': pg['categoria'],
                                   'extracto': extracto(texto, palabras), 'enlace': f"/intranet?doc={pg['id']}"})
            # Dins dels PDF: el document ha de tenir totes les paraules; s'obre a la pàgina on n'hi ha més
            for a in adjuntos.get(pg['id'], []):
                if not a['texto'] or not coincide(palabras, a['texto']):
                    continue
                pags = a['texto'].split('\f')
                n = max(range(len(pags)), key=lambda i: (sum(p in normalizar(pags[i]) for p in palabras), -i)) + 1
                href = (a['url'] or f"/api/paginas/{pg['id']}/adjuntos/{a['id']}") + f'#page={n}'
                resultados.append({'tipo': 'adjunto', 'id': a['id'], 'titulo': a['nombre'], 'carpeta': pg['categoria'],
                                   'pagina': pg['titulo'], 'pagina_id': pg['id'], 'pagina_pdf': n,
                                   'extracto': extracto(pags[n - 1], palabras), 'enlace': href, 'externo': True})
        for c in conexion.execute('SELECT nombre, introduccion FROM paginas_carpetas'):
            texto = texto_plano(c['introduccion'])
            if coincide(palabras, c['nombre'], texto):
                resultados.append({'tipo': 'carpeta', 'id': c['nombre'], 'titulo': c['nombre'],
                                   'extracto': extracto(texto, palabras),
                                   'enlace': '/intranet?carpeta=' + urllib.parse.quote(c['nombre'])})
        for a in conexion.execute('SELECT id, titulo, fecha, contenido, otros_asistentes FROM actas ORDER BY fecha DESC'):
            texto = texto_plano(a['contenido'])
            if coincide(palabras, a['titulo'], texto, a['otros_asistentes']):
                resultados.append({'tipo': 'acta', 'id': a['id'], 'titulo': a['titulo'], 'fecha': a['fecha'],
                                   'extracto': extracto(texto, palabras), 'enlace': f"/intranet?acta={a['id']}"})
        for n in conexion.execute('SELECT id, titulo, fecha, texto, autor FROM notas ORDER BY fecha DESC LIMIT 2000'):
            texto = texto_plano(n['texto'])
            if coincide(palabras, n['titulo'], texto):
                resultados.append({'tipo': 'nota', 'id': n['id'], 'titulo': n['titulo'] or n['fecha'], 'fecha': n['fecha'],
                                   'extracto': extracto(texto, palabras), 'enlace': '/intranet?seccion=diario'})
    conexion.close()
    return jsonify(resultados[:300])


# ---------------------------------------------------------------------------
# SOL·LICITUDS DE LA WEB (serveis i contacte)
# Totes les sol·licituds de la web (Pelagia, tanc, instruments, salinitat, fondejos,
# prototipatge, R+D+I i el formulari de contacte) es guarden aquí, a més d'enviar-se per
# correu a sio@. A la intranet es veuen, es responen (el correu surt cap al sol·licitant)
# i, si es demanen dies, es poden passar al calendari com a reserva.
# Estats: nova → en_curs → acceptada / rebutjada → tancada.
# ---------------------------------------------------------------------------
SOLICITUDES_DIR = os.path.join(os.path.dirname(DB_PATH), 'solicitudes')
ESTADOS_SOLICITUD = ('nova', 'en_curs', 'acceptada', 'rebutjada', 'tancada')
# Recurs del calendari per a cada tipus que reserva dies
RECURSO_DE_SOLICITUD = {'pelagia': 'pelagia', 'tanque': 'tanc', 'instrumento': 'instrument'}
WEB_PUBLICA = os.environ.get('SIO_WEB', 'https://sio.icm.csic.es')


def crear_tablas_solicitudes():
    conexion = conectar_bd()
    conexion.executescript("""
        CREATE TABLE IF NOT EXISTS solicitudes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo TEXT NOT NULL,
            nombre TEXT NOT NULL,
            email TEXT NOT NULL,
            institucion TEXT NOT NULL DEFAULT '',
            idioma TEXT NOT NULL DEFAULT '',
            asunto TEXT NOT NULL DEFAULT '',
            cuerpo TEXT NOT NULL DEFAULT '',
            dias TEXT NOT NULL DEFAULT '[]',
            instrumento_id INTEGER,
            adjunto_archivo TEXT NOT NULL DEFAULT '',
            adjunto_nombre TEXT NOT NULL DEFAULT '',
            adjunto_firmado INTEGER NOT NULL DEFAULT 0,
            estado TEXT NOT NULL DEFAULT 'nova',
            notas TEXT NOT NULL DEFAULT '',
            reserva_ids TEXT NOT NULL DEFAULT '[]',
            creado TEXT NOT NULL DEFAULT (datetime('now')),
            actualizado TEXT NOT NULL DEFAULT (datetime('now')),
            actualizado_por TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS solicitudes_mensajes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            solicitud_id INTEGER NOT NULL REFERENCES solicitudes(id) ON DELETE CASCADE,
            autor TEXT NOT NULL DEFAULT '',
            texto TEXT NOT NULL,
            creado TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS solicitudes_estado ON solicitudes(estado);
    """)
    conexion.commit()
    conexion.close()
    os.makedirs(SOLICITUDES_DIR, exist_ok=True)


crear_tablas_solicitudes()


def pdf_firmado(contenido):
    """Té una signatura digital (PAdES/PKCS#7: AutoFirma, Adobe amb certificat...)?"""
    return bool(contenido) and b'/ByteRange' in contenido and (
        b'/Sig' in contenido or b'adbe.pkcs7' in contenido or b'ETSI.CAdES' in contenido)


def guardar_solicitud(datos):
    """Desa una sol·licitud que arriba de la web. Torna l'id."""
    conexion = conectar_bd()
    archivo = ''
    if datos.get('adjunto_contenido') is not None:
        extension = os.path.splitext(datos['adjunto_nombre'])[1].lower() or '.pdf'
        archivo = f'{uuid.uuid4().hex}{extension}'
        with open(os.path.join(SOLICITUDES_DIR, archivo), 'wb') as f:
            f.write(datos['adjunto_contenido'])
    cursor = conexion.execute(
        'INSERT INTO solicitudes (tipo, nombre, email, institucion, idioma, asunto, cuerpo, dias, instrumento_id, '
        'adjunto_archivo, adjunto_nombre, adjunto_firmado) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (datos['tipo'], datos['nombre'], datos['email'], datos.get('institucion', ''), datos.get('idioma', ''),
         datos.get('asunto', ''), datos.get('cuerpo', ''), json_lib.dumps(datos.get('dias') or []),
         datos.get('instrumento_id'), archivo, datos.get('adjunto_nombre', '') if archivo else '',
         1 if datos.get('firmado') else 0))
    conexion.commit()
    conexion.close()
    return cursor.lastrowid


def solicitud_json(conexion, fila, completa=False):
    d = dict(fila)
    d.pop('adjunto_archivo', None)
    for c in ('dias', 'reserva_ids'):
        try:
            d[c] = json_lib.loads(d[c] or '[]')
        except ValueError:
            d[c] = []
    d['tiene_adjunto'] = bool(fila['adjunto_archivo'])
    d['enlace_adjunto'] = f"/api/solicitudes/{fila['id']}/adjunto" if fila['adjunto_archivo'] else None
    if fila['instrumento_id']:
        i = conexion.execute('SELECT nombre, numero_serie FROM instrumentos WHERE id = ?', (fila['instrumento_id'],)).fetchone()
        d['instrumento'] = (i['nombre'] + (f" ({i['numero_serie']})" if i['numero_serie'] else '')) if i else ''
    d['puede_reservar'] = fila['tipo'] in RECURSO_DE_SOLICITUD and bool(d['dias'])
    d['ocupados'] = dias_ocupados(conexion, RECURSO_DE_SOLICITUD[fila['tipo']], fila['instrumento_id'],
                                  [x for x in d['dias'] if fecha_valida(x)], d['reserva_ids']) if d['puede_reservar'] else []
    for c in ('personas', 'calendario_ids'):
        if c in d:
            try:
                d[c] = json_lib.loads(d[c] or '[]')
            except ValueError:
                d[c] = []
    if completa:
        d['mensajes'] = [dict(m) for m in conexion.execute(
            'SELECT * FROM solicitudes_mensajes WHERE solicitud_id = ? ORDER BY id', (fila['id'],))]
        d['equipo'] = [dict(u) for u in conexion.execute(
            'SELECT id, nombre, plantilla FROM usuarios WHERE activo = 1 ORDER BY plantilla DESC, nombre')]
    else:
        d['cuerpo'] = d['cuerpo'][:300]
    return d


@app.route('/api/solicitudes', methods=['GET'])
@requiere_login
def listar_solicitudes():
    conexion = conectar_bd()
    filas = conexion.execute('SELECT * FROM solicitudes ORDER BY (estado = \'nova\') DESC, id DESC LIMIT 500').fetchall()
    respuesta = [solicitud_json(conexion, f) for f in filas]
    conexion.close()
    return jsonify(respuesta)


@app.route('/api/solicitudes/pendientes', methods=['GET'])
@requiere_login
def solicitudes_pendientes():
    conexion = conectar_bd()
    n = conexion.execute("SELECT COUNT(*) FROM solicitudes WHERE estado = 'nova'").fetchone()[0]
    en_curso = conexion.execute("SELECT COUNT(*) FROM solicitudes WHERE estado = 'en_curs'").fetchone()[0]
    conexion.close()
    return jsonify({'nuevas': n, 'en_curso': en_curso})


@app.route('/api/solicitudes/<int:id>', methods=['GET', 'PUT', 'DELETE'])
@requiere_login
def gestionar_solicitud(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM solicitudes WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if request.method == 'DELETE':
        if not session.get('es_admin'):
            conexion.close()
            return jsonify({"error": "Solo administradores"}), 403
        if fila['adjunto_archivo']:
            try:
                os.remove(os.path.join(SOLICITUDES_DIR, fila['adjunto_archivo']))
            except FileNotFoundError:
                pass
        conexion.execute('DELETE FROM solicitudes_mensajes WHERE solicitud_id = ?', (id,))
        conexion.execute('DELETE FROM solicitudes WHERE id = ?', (id,))
        conexion.commit()
        conexion.close()
        return jsonify({"ok": True})
    if request.method == 'PUT':
        datos = request.get_json(silent=True) or {}
        estado = datos.get('estado', fila['estado'])
        notas = str(datos.get('notas', fila['notas']) or '')[:5000]
        if estado not in ESTADOS_SOLICITUD:
            conexion.close()
            return jsonify({"error": "Datos incorrectos"}), 400
        conexion.execute("UPDATE solicitudes SET estado = ?, notas = ?, actualizado = datetime('now'), actualizado_por = ? WHERE id = ?",
                         (estado, notas, nombre_sesion(), id))
        conexion.commit()
        fila = conexion.execute('SELECT * FROM solicitudes WHERE id = ?', (id,)).fetchone()
    respuesta = solicitud_json(conexion, fila, completa=True)
    conexion.close()
    return jsonify(respuesta)


@app.route('/api/solicitudes/<int:id>/adjunto', methods=['GET'])
@requiere_login
def adjunto_solicitud(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT adjunto_archivo, adjunto_nombre FROM solicitudes WHERE id = ?', (id,)).fetchone()
    conexion.close()
    if not fila or not fila['adjunto_archivo']:
        return jsonify({"error": "No existe"}), 404
    en_linea = fila['adjunto_archivo'].lower().endswith('.pdf')
    respuesta = send_from_directory(SOLICITUDES_DIR, fila['adjunto_archivo'], download_name=fila['adjunto_nombre'] or fila['adjunto_archivo'],
                                    as_attachment=not en_linea, max_age=0)
    respuesta.headers['Cache-Control'] = 'private, no-cache'
    respuesta.headers['X-Content-Type-Options'] = 'nosniff'
    return respuesta


@app.route('/api/solicitudes/<int:id>/respuesta', methods=['POST'])
@requiere_login
def responder_solicitud(id):
    """Envia un correu al sol·licitant (Reply-To: sio@) i el desa a l'historial."""
    datos = request.get_json(silent=True) or {}
    texto = str(datos.get('texto', '') or '').strip()
    estado = datos.get('estado')
    if not texto or len(texto) > 10000:
        return jsonify({"error": "Escribe la respuesta"}), 400
    if estado is not None and estado not in ESTADOS_SOLICITUD:
        return jsonify({"error": "Datos incorrectos"}), 400
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM solicitudes WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    if not os.environ.get('SIO_SMTP_HOST'):
        conexion.close()
        return jsonify({"error": "Envío no configurado en el servidor"}), 503
    mensaje = EmailMessage()
    asunto = fila['asunto'] or 'Sol·licitud al SIO'
    mensaje['Subject'] = asunto if asunto.lower().startswith('re:') else f'Re: {asunto}'
    mensaje['From'] = os.environ.get('SIO_SMTP_FROM', CONTACTO_DESTINO)
    mensaje['To'] = fila['email']
    mensaje['Reply-To'] = CONTACTO_DESTINO
    mensaje['Cc'] = CONTACTO_DESTINO
    mensaje.set_content(f"{texto}\n\n--\n{nombre_sesion()}\nServei d'Enginyeria Oceanogràfica (SIO) · Institut de Ciències del Mar (ICM-CSIC)\n"
                        f"{CONTACTO_DESTINO} · {WEB_PUBLICA}\n")
    try:
        enviar_correo(mensaje)
    except Exception as e:
        print('Error enviant la resposta:', e)
        conexion.close()
        return jsonify({"error": "No se ha podido enviar el correo"}), 502
    conexion.execute('INSERT INTO solicitudes_mensajes (solicitud_id, autor, texto) VALUES (?, ?, ?)', (id, nombre_sesion(), texto))
    nuevo = estado or ('en_curs' if fila['estado'] == 'nova' else fila['estado'])
    conexion.execute("UPDATE solicitudes SET estado = ?, actualizado = datetime('now'), actualizado_por = ? WHERE id = ?",
                     (nuevo, nombre_sesion(), id))
    conexion.commit()
    fila = conexion.execute('SELECT * FROM solicitudes WHERE id = ?', (id,)).fetchone()
    respuesta = solicitud_json(conexion, fila, completa=True)
    conexion.close()
    return jsonify(respuesta)


def dias_ocupados(conexion, recurso, instrumento_id, dias, excluir=()):
    """Dies (de la llista) que el recurs ja té reservats; per a un instrument, tota la seva família."""
    if not dias:
        return []
    condiciones, valores = ['recurso = ?', 'inicio <= ?', 'fin >= ?'], [recurso, max(dias), min(dias)]
    if recurso == 'instrument':
        if not instrumento_id:
            return []
        familia = sorted(familia_instrumento(conexion, instrumento_id))
        condiciones.append(f"instrumento_id IN ({','.join('?' * len(familia))})")
        valores += familia
    if excluir:
        condiciones.append(f"id NOT IN ({','.join('?' * len(excluir))})")
        valores += list(excluir)
    filas = conexion.execute(f'SELECT inicio, fin FROM reservas WHERE {" AND ".join(condiciones)}', valores).fetchall()
    return sorted(d for d in set(dias) if any(f['inicio'] <= d <= f['fin'] for f in filas))


def texto_tramos(dias):
    """['2026-12-15','2026-12-16','2027-01-03'] → '15/12/2026–16/12/2026, 03/01/2027'"""
    a_texto = lambda d: '/'.join(reversed(d.split('-')))
    return ', '.join(a_texto(a) if a == b else f'{a_texto(a)}–{a_texto(b)}' for a, b in tramos_de_dias(dias))


def tramos_de_dias(dias):
    """['2026-12-09','2026-12-10','2026-12-12'] → [('2026-12-09','2026-12-10'), ('2026-12-12','2026-12-12')]"""
    fechas = sorted({date.fromisoformat(d) for d in dias})
    tramos = []
    for f in fechas:
        if tramos and (f - tramos[-1][1]).days == 1:
            tramos[-1][1] = f
        else:
            tramos.append([f, f])
    return [(a.isoformat(), b.isoformat()) for a, b in tramos]


@app.route('/api/solicitudes/<int:id>/reserva', methods=['POST'])
@requiere_login
def reservar_solicitud(id):
    """Passa els dies demanats al calendari com a reserva (una per cada tram de dies seguits)."""
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM solicitudes WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    recurso = RECURSO_DE_SOLICITUD.get(fila['tipo'])
    try:
        dias = [d for d in json_lib.loads(fila['dias'] or '[]') if fecha_valida(d)]
    except ValueError:
        dias = []
    if not recurso or not dias or (recurso == 'instrument' and not fila['instrumento_id']):
        conexion.close()
        return jsonify({"error": "Esta solicitud no tiene días que reservar"}), 400
    para = fila['nombre'] + (f" ({fila['institucion']})" if fila['institucion'] else '')
    ids = json_lib.loads(fila['reserva_ids'] or '[]')
    for inicio, fin in tramos_de_dias(dias):
        cursor = conexion.execute(
            'INSERT INTO reservas (recurso, instrumento_id, inicio, fin, usuario_id, para, proposito, creado_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (recurso, fila['instrumento_id'] if recurso == 'instrument' else None, inicio, fin, session.get('usuario_id'),
             para[:200], f"Sol·licitud web nº {id}", session.get('usuario_id')))
        ids.append(cursor.lastrowid)
    conexion.execute("UPDATE solicitudes SET reserva_ids = ?, estado = CASE WHEN estado IN ('nova', 'en_curs') THEN 'acceptada' ELSE estado END, "
                     "actualizado = datetime('now'), actualizado_por = ? WHERE id = ?", (json_lib.dumps(ids), nombre_sesion(), id))
    conexion.commit()
    fila = conexion.execute('SELECT * FROM solicitudes WHERE id = ?', (id,)).fetchone()
    respuesta = solicitud_json(conexion, fila, completa=True)
    conexion.close()
    return jsonify(respuesta)



# ---------- Registrar el servei: calendari, diari d'activitat i carpeta «Serveis» ----------
CARPETA_SERVEIS = 'Serveis'
SUBCARPETA_SERVEIS = {'pelagia': 'Pelagia', 'tanque': 'Tancs de proves', 'instrumento': 'Instrumentació',
                      'salinidad': 'Salinitat', 'fondeo': 'Fondejos', 'prototipado': 'Prototipatge',
                      'idi': 'R+D+I', 'contacto': 'Consultes'}
NOMBRE_SERVICIO = {'pelagia': 'Pelagia', 'tanque': 'Tancs de proves', 'instrumento': "Préstec d'instrument",
                   'salinidad': 'Anàlisi de salinitat', 'fondeo': 'Fondeig', 'prototipado': 'Prototipatge',
                   'idi': 'R+D+I', 'contacto': 'Consulta'}


def crear_columnas_servicio():
    conexion = conectar_bd()
    columnas = {c['name'] for c in conexion.execute('PRAGMA table_info(solicitudes)')}
    for columna, tipo in (('personas', "TEXT NOT NULL DEFAULT '[]'"), ('calendario_ids', "TEXT NOT NULL DEFAULT '[]'"),
                          ('nota_id', 'INTEGER'), ('pagina_id', 'INTEGER')):
        if columna not in columnas:
            conexion.execute(f'ALTER TABLE solicitudes ADD COLUMN {columna} {tipo}')
    conexion.commit()
    conexion.close()


crear_columnas_servicio()


def esc_html(texto):
    return (str(texto or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


@app.route('/api/solicitudes/<int:id>/registrar', methods=['POST'])
@requiere_login
def registrar_servicio(id):
    """Acceptar i deixar constància del servei: reserva del recurs, persones del SIO implicades al
    calendari (compten per als avisos de falta de personal), nota al diari d'activitat i pàgina a la
    carpeta «Serveis» de la documentació amb els documents (pla de campanya, document de préstec...)."""
    datos = request.get_json(silent=True) or {}
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM solicitudes WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    validos = {u['id']: u['nombre'] for u in conexion.execute('SELECT id, nombre FROM usuarios WHERE activo = 1')}
    personas = []
    for p in datos.get('personas') or []:
        try:
            p = int(p)
        except (TypeError, ValueError):
            continue
        if p in validos and p not in personas:
            personas.append(p)
    try:
        dias = [d for d in json_lib.loads(fila['dias'] or '[]') if fecha_valida(d)]
    except ValueError:
        dias = []
    tramos = tramos_de_dias(dias) if dias else []
    servicio = NOMBRE_SERVICIO.get(fila['tipo'], fila['tipo'])
    quien = fila['nombre'] + (f" ({fila['institucion']})" if fila['institucion'] else '')
    instrumento = ''
    if fila['instrumento_id']:
        i = conexion.execute('SELECT nombre, numero_serie FROM instrumentos WHERE id = ?', (fila['instrumento_id'],)).fetchone()
        instrumento = (i['nombre'] + (f" ({i['numero_serie']})" if i['numero_serie'] else '')) if i else ''
    titulo = f"{servicio}{' · ' + instrumento if instrumento else ''} · {quien}"
    nombres = [validos[p] for p in personas]
    hechos = {}

    # 1. Reserva del recurs (si en té i encara no s'ha fet)
    reservas = json_lib.loads(fila['reserva_ids'] or '[]')
    recurso = RECURSO_DE_SOLICITUD.get(fila['tipo'])
    if datos.get('reserva') and recurso and tramos and not reservas and (recurso != 'instrument' or fila['instrumento_id']):
        for inicio, fin in tramos:
            cursor = conexion.execute(
                'INSERT INTO reservas (recurso, instrumento_id, inicio, fin, usuario_id, para, proposito, creado_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (recurso, fila['instrumento_id'] if recurso == 'instrument' else None, inicio, fin,
                 personas[0] if personas else session.get('usuario_id'), quien[:200], f"Sol·licitud web nº {id}", session.get('usuario_id')))
            reservas.append(cursor.lastrowid)
        hechos['reserva'] = len(tramos)

    # 2. Persones implicades al calendari (tipus «servei»: compten com a ocupades)
    cal_ids = json_lib.loads(fila['calendario_ids'] or '[]')
    if datos.get('calendario') and personas and tramos and not cal_ids:
        for p in personas:
            for inicio, fin in tramos:
                cursor = conexion.execute(
                    'INSERT INTO calendario (usuario_id, tipo, inicio, fin, nota, creado_por) VALUES (?, ?, ?, ?, ?, ?)',
                    (p, 'servei', inicio, fin, f"{servicio}{' · ' + instrumento if instrumento else ''}: {quien}"[:500], session.get('usuario_id')))
                cal_ids.append(cursor.lastrowid)
        hechos['calendario'] = len(cal_ids)

    detalle = ('<ul>'
               f"<li><p><strong>Servei:</strong> {esc_html(servicio)}{' — ' + esc_html(instrumento) if instrumento else ''}</p></li>"
               f"<li><p><strong>Sol·licitant:</strong> {esc_html(quien)} · <a href=\"mailto:{esc_html(fila['email'])}\">{esc_html(fila['email'])}</a></p></li>"
               + (f"<li><p><strong>Dies:</strong> {esc_html(', '.join('/'.join(reversed(d.split('-'))) for d in dias))}</p></li>" if dias else '')
               + (f"<li><p><strong>Personal del SIO implicat:</strong> {esc_html(', '.join(nombres))}</p></li>" if nombres else '')
               + f"<li><p><strong>Sol·licitud web:</strong> <a href=\"/intranet?solicitud={id}\">nº {id}</a></p></li></ul>")

    # 3. Nota al diari d'activitat
    nota_id = fila['nota_id']
    if datos.get('diario') and not nota_id:
        cursor = conexion.execute(
            'INSERT INTO notas (fecha, titulo, texto, tipo, visibilidad, proyecto_id, horas, para, usuario_id, autor) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (dias[0] if dias else date.today().isoformat(), f'Servei: {titulo}'[:200], detalle, 'servei', 'interna', None, None,
             quien[:200], session.get('usuario_id'), nombre_sesion()))
        nota_id = cursor.lastrowid
        hechos['diario'] = nota_id

    # 4. Pàgina a la carpeta «Serveis» amb els documents
    pagina_id = fila['pagina_id']
    if datos.get('servicios') and not pagina_id:
        titulo_pag = f"{dias[0] if dias else fila['creado'][:10]} · {titulo}"[:200]
        carpeta_pag = f"{CARPETA_SERVEIS} / {SUBCARPETA_SERVEIS.get(fila['tipo'], 'Altres')}"
        contenido = (detalle + '<h2>Sol·licitud</h2><p>' + esc_html(fila['cuerpo']).replace('\n', '<br>') + '</p>'
                     + (f"<h2>Notes internes</h2><p>{esc_html(fila['notas']).replace(chr(10), '<br>')}</p>" if fila['notas'] else ''))
        nombre = nombre_sesion()
        cursor = conexion.execute(
            'INSERT INTO paginas (titulo, categoria, contenido, creado_por, creado_por_id, actualizado_por) VALUES (?, ?, ?, ?, ?, ?)',
            (titulo_pag, carpeta_pag, contenido, nombre, session.get('usuario_id'), nombre))
        pagina_id = cursor.lastrowid
        conexion.execute('INSERT INTO paginas_versiones (pagina_id, titulo, categoria, contenido, editado_por) VALUES (?, ?, ?, ?, ?)',
                         (pagina_id, titulo_pag, carpeta_pag, contenido, nombre))
        if fila['adjunto_archivo']:
            origen = os.path.join(SOLICITUDES_DIR, fila['adjunto_archivo'])
            if os.path.exists(origen):
                extension = fila['adjunto_archivo'].rsplit('.', 1)[-1].lower()
                destino = f'{uuid.uuid4().hex}.{extension}'
                shutil.copyfile(origen, os.path.join(DOCS_DIR, destino))
                conexion.execute(
                    'INSERT INTO paginas_adjuntos (pagina_id, nombre, archivo, formato, tamano, subido_por, subido_por_id, texto) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    (pagina_id, fila['adjunto_nombre'] or destino, destino, EXTENSIONES_DOC.get(extension, extension.upper()),
                     os.path.getsize(origen), nombre, session.get('usuario_id'),
                     texto_de_pdf(os.path.join(DOCS_DIR, destino)) if extension == 'pdf' else ''))
        hechos['servicios'] = pagina_id

    estado = 'acceptada' if fila['estado'] in ('nova', 'en_curs') and (hechos.get('reserva') or hechos.get('calendario')) else fila['estado']
    conexion.execute(
        "UPDATE solicitudes SET personas = ?, reserva_ids = ?, calendario_ids = ?, nota_id = ?, pagina_id = ?, estado = ?, "
        "actualizado = datetime('now'), actualizado_por = ? WHERE id = ?",
        (json_lib.dumps(personas), json_lib.dumps(reservas), json_lib.dumps(cal_ids), nota_id, pagina_id, estado, nombre_sesion(), id))
    conexion.commit()
    fila = conexion.execute('SELECT * FROM solicitudes WHERE id = ?', (id,)).fetchone()
    respuesta = solicitud_json(conexion, fila, completa=True)
    respuesta['hechos'] = hechos
    conexion.close()
    return jsonify(respuesta)


# ---------------------------------------------------------------------------
# PETICIÓ DE PRESSUPOST ANUAL (necessitats de compra)
# Durant l'any, qualsevol del SIO apunta el que caldrà comprar (instruments, informàtica,
# maquinària, fungible...) amb el preu aproximat i per què. Quan toca fer la petició anual de
# pressupost, el cap ho té tot recollit per any, categoria i prioritat, i ho pot exportar.
# ---------------------------------------------------------------------------
# Només material inventariable (el fungible no va a la petició anual)
CATEGORIAS_NECESIDAD = ('instrumentacio', 'informatica', 'maquinaria', 'vehicles', 'altres')
TIPOS_NECESIDAD = ('inventariable', 'fungible')
PRIORIDADES_NECESIDAD = ('alta', 'mitjana', 'baixa')
ESTADOS_NECESIDAD = ('proposta', 'inclosa', 'aprovada', 'denegada', 'comprada')
# Data de tancament: l'1 de desembre és l'últim dia per apuntar material a la petició de l'any següent.
# Després, la petició oberta passa a ser la de l'any de després. Els anys tancats només es consulten
# (i se'n pot canviar l'estat i l'import aprovat, que arriben més tard).
TANCAMENT_NECESIDADES = (12, 1)


def anyo_necesidades_abierto(hoy=None):
    hoy = hoy or date.today()
    return hoy.year + 1 if (hoy.month, hoy.day) <= TANCAMENT_NECESIDADES else hoy.year + 2


def cierre_necesidades(anyo):
    mes, dia = TANCAMENT_NECESIDADES
    return date(anyo - 1, mes, dia).isoformat()


def crear_tablas_necesidades():
    conexion = conectar_bd()
    conexion.execute("""CREATE TABLE IF NOT EXISTS necesidades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        anyo INTEGER NOT NULL,
        concepto TEXT NOT NULL,
        categoria TEXT NOT NULL DEFAULT 'altres',
        tipo TEXT NOT NULL DEFAULT 'inventariable',
        cantidad INTEGER NOT NULL DEFAULT 1,
        precio REAL NOT NULL DEFAULT 0,
        prioridad TEXT NOT NULL DEFAULT 'mitjana',
        justificacion TEXT NOT NULL DEFAULT '',
        enlace TEXT NOT NULL DEFAULT '',
        estado TEXT NOT NULL DEFAULT 'proposta',
        importe_aprobado REAL,
        solicitante_id INTEGER REFERENCES usuarios(id),
        creado_por_id INTEGER,
        creado TEXT NOT NULL DEFAULT (datetime('now')),
        actualizado TEXT NOT NULL DEFAULT (datetime('now')),
        actualizado_por TEXT NOT NULL DEFAULT ''
    )""")
    conexion.commit()
    conexion.close()


crear_tablas_necesidades()


def validar_necesidad(conexion, datos):
    concepto = str(datos.get('concepto', '') or '').strip()
    if not concepto:
        return None, "Escribe qué hace falta"
    if len(concepto) > 200:
        return None, "Algún campo es demasiado largo"
    try:
        anyo = int(datos.get('anyo') or anyo_necesidades_abierto())
        cantidad = int(datos.get('cantidad') or 1)
        precio = round(float(str(datos.get('precio') or 0).replace(',', '.')), 2)
        aprobado = datos.get('importe_aprobado')
        aprobado = None if aprobado in (None, '') else round(float(str(aprobado).replace(',', '.')), 2)
    except (TypeError, ValueError):
        return None, "Importe no válido"
    if not 2020 <= anyo <= 2100 or not 1 <= cantidad <= 9999 or not 0 <= precio <= 10_000_000 or (aprobado is not None and not 0 <= aprobado <= 100_000_000):
        return None, "Importe no válido"
    campos = {'categoria': CATEGORIAS_NECESIDAD, 'tipo': TIPOS_NECESIDAD, 'prioridad': PRIORIDADES_NECESIDAD, 'estado': ESTADOS_NECESIDAD}
    valores = {}
    for campo, opciones in campos.items():
        v = datos.get(campo) or opciones[0 if campo != 'prioridad' else 1]
        if v not in opciones:
            return None, "Datos incorrectos"
        valores[campo] = v
    enlace = str(datos.get('enlace', '') or '').strip()[:500]
    justificacion = str(datos.get('justificacion', '') or '').strip()[:3000]
    solicitante = datos.get('solicitante_id') or session.get('usuario_id')
    try:
        solicitante = int(solicitante) if solicitante else None
    except (TypeError, ValueError):
        solicitante = None
    if solicitante and not usuario_existe(conexion, solicitante):
        return None, "La persona no existe"
    return {'anyo': anyo, 'concepto': concepto, 'cantidad': cantidad, 'precio': precio, 'importe_aprobado': aprobado,
            'enlace': enlace, 'justificacion': justificacion, 'solicitante_id': solicitante, **valores}, None


def necesidad_json(fila):
    d = dict(fila)
    d['importe'] = round(d['cantidad'] * d['precio'], 2)
    d['puede_borrar'] = bool(session.get('es_admin')) or d['creado_por_id'] == session.get('usuario_id')
    return d


@app.route('/api/necesidades', methods=['GET', 'POST'])
@requiere_login
def gestionar_necesidades():
    conexion = conectar_bd()
    abierto = anyo_necesidades_abierto()
    if request.method == 'POST':
        # Sempre a la petició oberta
        valores, error = validar_necesidad(conexion, {**(request.get_json(silent=True) or {}), 'anyo': abierto})
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        columnas = list(valores) + ['creado_por_id', 'actualizado_por']
        conexion.execute(f"INSERT INTO necesidades ({', '.join(columnas)}) VALUES ({', '.join('?' * len(columnas))})",
                         list(valores.values()) + [session.get('usuario_id'), nombre_sesion()])
        conexion.commit()
    filas = conexion.execute(
        'SELECT n.*, u.nombre AS solicitante FROM necesidades n LEFT JOIN usuarios u ON u.id = n.solicitante_id '
        "ORDER BY n.anyo DESC, CASE n.prioridad WHEN 'alta' THEN 0 WHEN 'mitjana' THEN 1 ELSE 2 END, n.categoria, n.id").fetchall()
    usuarios = [dict(u) for u in conexion.execute('SELECT id, nombre FROM usuarios WHERE activo = 1 ORDER BY nombre')]
    conexion.close()
    return jsonify({'necesidades': [necesidad_json(f) for f in filas], 'usuarios': usuarios,
                    'anyo_abierto': abierto, 'cierre': cierre_necesidades(abierto)}), (201 if request.method == 'POST' else 200)


@app.route('/api/necesidades/<int:id>', methods=['PUT', 'DELETE'])
@requiere_login
def modificar_necesidad(id):
    conexion = conectar_bd()
    fila = conexion.execute('SELECT * FROM necesidades WHERE id = ?', (id,)).fetchone()
    if not fila:
        conexion.close()
        return jsonify({"error": "No existe"}), 404
    cerrado = fila['anyo'] != anyo_necesidades_abierto()
    if request.method == 'DELETE':
        if cerrado:
            conexion.close()
            return jsonify({"error": "La petición de ese año está cerrada"}), 403
        if not (session.get('es_admin') or fila['creado_por_id'] == session.get('usuario_id')):
            conexion.close()
            return jsonify({"error": "Solo puede borrarlo quien lo creó o un administrador"}), 403
        conexion.execute('DELETE FROM necesidades WHERE id = ?', (id,))
    else:
        # Tothom pot editar (és una llista de l'equip); es guarda qui ho ha canviat
        cambios = request.get_json(silent=True) or {}
        if cerrado:
            # Any tancat: només l'estat i l'import aprovat
            cambios = {k: v for k, v in cambios.items() if k in ('estado', 'importe_aprobado')}
        cambios.pop('anyo', None)
        datos = {**dict(fila), **cambios}
        valores, error = validar_necesidad(conexion, datos)
        if error:
            conexion.close()
            return jsonify({"error": error}), 400
        conexion.execute(f"UPDATE necesidades SET {', '.join(c + ' = ?' for c in valores)}, actualizado = datetime('now'), "
                         'actualizado_por = ? WHERE id = ?', list(valores.values()) + [nombre_sesion(), id])
    conexion.commit()
    conexion.close()
    return gestionar_necesidades()



# ---------- Boia del Somorrostro: les dades d'ara (finestra de la portada) ----------
# Les mateixes que la targeta «Ara» del tauler: vent, temperatura de l'aigua i de l'aire, de l'ERDDAP
# d'ICATMAR. Es llegeixen com a molt cada 10 minuts (la boia en dona cada 20) i només si tenen menys de 3 h.
ERDDAP_BOIA = 'https://erddap.icatmar.cat/erddap/tabledap/'
_boia_cache = {'t': 0.0, 'datos': None}


def _ultim_valor_erddap(dataset, variables):
    """Últim valor vàlid de cada variable a les darreres 3 hores: {var: (hora_iso, valor)}."""
    desde = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 3 * 3600))
    url = f"{ERDDAP_BOIA}{dataset}.csv?time,{','.join(variables)}&time%3E={desde}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'SIO-web'}), timeout=8) as r:
        linies = r.read(500_000).decode('utf-8', 'replace').strip().splitlines()
    resultat = {}
    for linia in linies[2:]:              # capçalera i unitats
        camps = linia.split(',')
        if len(camps) != len(variables) + 1:
            continue
        for var, valor in zip(variables, camps[1:]):
            try:
                v = float(valor)
            except ValueError:
                continue
            if v == v:                    # no NaN
                resultat[var] = (camps[0], v)
    return resultat


@app.route('/api/boia/ara')
def boia_ara():
    ara = time.time()
    if _boia_cache['datos'] is None or ara - _boia_cache['t'] > 600:
        datos = {}
        try:
            meteo = _ultim_valor_erddap('BUOY_SOMO_METEO', ['WSPD', 'WDIR', 'DRYT'])
            ctd = _ultim_valor_erddap('BUOY_SOMO_CTD', ['TEMP'])
            for clau, (font, var) in {'vent': (meteo, 'WSPD'), 'direccio': (meteo, 'WDIR'),
                                      'aire': (meteo, 'DRYT'), 'aigua': (ctd, 'TEMP')}.items():
                if var in font:
                    datos[clau] = round(font[var][1], 1)
            horas = [v[0] for f in (meteo, ctd) for v in f.values()]
            if horas:
                datos['hora'] = max(horas)
        except Exception as e:            # sense dades: la finestra no les ensenya
            app.logger.warning('Boia: no s\'han pogut llegir les dades: %s', e)
            if _boia_cache['datos'] is not None and ara - _boia_cache['t'] < 3 * 3600:
                datos = _boia_cache['datos']
        _boia_cache.update(t=ara, datos=datos)
    resp = jsonify(_boia_cache['datos'])
    resp.headers['Cache-Control'] = 'public, max-age=300'
    return resp


if __name__ == '__main__':
    if not login_configurado():
        print("⚠️  Faltan SIO_SECRET_KEY, SIO_ADMIN_USER o SIO_ADMIN_PASSWORD_HASH: la intranet no podrá iniciar sesión")
    print("🚀 Arrancando el motor del SIO en http://127.0.0.1:5000 ...")
    app.run(host='127.0.0.1', port=5000, debug=os.environ.get('FLASK_DEBUG') == '1')