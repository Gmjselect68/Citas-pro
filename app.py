from flask import Flask, request, redirect, render_template_string, flash, session, jsonify, url_for, send_file
import sqlite3
import os
import secrets
import json
from pathlib import Path
import re
import unicodedata
from functools import wraps
from datetime import datetime, timedelta
from io import BytesIO
from urllib.parse import quote
import qrcode
from qrcode.image.svg import SvgPathImage

app = Flask(__name__)
SECRET_FILE = os.environ.get("CITA_PRO_SECRET_FILE", "cita_pro.secret")
SECRET_ENV = os.environ.get("CITA_PRO_SECRET_KEY", "").strip()

if SECRET_ENV:
    app.secret_key = SECRET_ENV
elif os.environ.get("RAILWAY_ENVIRONMENT"):
    raise RuntimeError("Falta configurar CITA_PRO_SECRET_KEY en Railway")
elif os.path.exists(SECRET_FILE):
    with open(SECRET_FILE, "r") as f:
        app.secret_key = f.read().strip()
else:
    with open(SECRET_FILE, "w") as f:
        f.write(secrets.token_hex(32))
    app.secret_key = Path(SECRET_FILE).read_text().strip()

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("CITA_PRO_BASE_URL", "").startswith("https://"),
    # Tres imágenes de hasta 5 MB más margen para el multipart.
    MAX_CONTENT_LENGTH=17 * 1024 * 1024,
)


@app.errorhandler(413)
def solicitud_demasiado_grande(_error):
    return "La solicitud supera el límite permitido de 17 MB.", 413


@app.context_processor
def inyectar_token_csrf():
    def csrf_token():
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token
    return {"csrf_token": csrf_token}


@app.template_filter("from_json")
def filtro_json_seguro(valor):
    try:
        resultado = json.loads(valor or "[]")
        return resultado if isinstance(resultado, list) else []
    except (ValueError, TypeError):
        return []


@app.before_request
def proteger_solicitudes_post():
    if request.method == "POST" and request.endpoint != "mp_webhook":
        token_sesion = session.get("_csrf_token")
        token_formulario = request.form.get("_csrf_token", "")
        if (
            not token_sesion
            or not token_formulario
            or not secrets.compare_digest(
                str(token_sesion), str(token_formulario)
            )
        ):
            return "Solicitud rechazada: token CSRF inválido.", 400

DB = os.environ.get("CITA_PRO_DB_PATH", "citas.db")
# En producción configura esta ruta en un volumen persistente de Railway.
UPLOAD_DIR = Path(os.environ.get("CITA_PRO_UPLOAD_DIR", "uploads/servicios"))
MAX_FOTO_BYTES = 5 * 1024 * 1024
TIPOS_FOTO = {
    "image/jpeg": (".jpg", b"\xff\xd8\xff"),
    "image/png": (".png", b"\x89PNG\r\n\x1a\n"),
    "image/webp": (".webp", b"RIFF"),
}


def guardar_fotos_servicio(archivos):
    # Rechazar el exceso antes de leer los contenidos para limitar memoria.
    archivos_validos = [a for a in archivos if a and a.filename]
    if len(archivos_validos) > 3:
        raise ValueError("Puedes subir hasta 3 fotografías por servicio.")

    fotos = []
    for archivo in archivos_validos:
        contenido = archivo.read(MAX_FOTO_BYTES + 1)
        archivo.stream.seek(0)
        if len(contenido) > MAX_FOTO_BYTES:
            raise ValueError("Cada fotografía debe pesar máximo 5 MB.")
        mime = (archivo.mimetype or "").lower()
        if mime not in TIPOS_FOTO:
            raise ValueError("Solo se permiten imágenes JPG, PNG o WEBP.")
        extension, firma = TIPOS_FOTO[mime]
        if not contenido.startswith(firma):
            raise ValueError("Una fotografía no tiene un formato válido.")
        if mime == "image/webp" and contenido[8:12] != b"WEBP":
            raise ValueError("La imagen WEBP no es válida.")
        fotos.append((secrets.token_hex(16) + extension, contenido, mime))

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    guardadas = []
    try:
        for nombre, contenido, _mime in fotos:
            destino = UPLOAD_DIR / nombre
            with destino.open("xb") as f:
                f.write(contenido)
            guardadas.append(nombre)
    except Exception:
        eliminar_fotos_servicio(guardadas)
        raise
    return guardadas


def eliminar_fotos_servicio(nombres):
    for nombre in nombres:
        if re.fullmatch(r"[a-f0-9]{32}\.(?:jpg|png|webp)", str(nombre)):
            (UPLOAD_DIR / nombre).unlink(missing_ok=True)


ESTILO = """
<style>
:root{
 --fondo:#080d1b;
 --superficie:#111a30;
 --superficie2:#182440;
 --borde:#293957;
 --texto:#edf3ff;
 --texto-suave:#9eacc4;
 --azul:#3978ed;
 --azul-hover:#528cff;
 --dorado:#d6b36a;
 --sombra:0 12px 32px rgba(0,0,0,.24);
}
*{box-sizing:border-box}
html{min-height:100%;background:var(--fondo)}
body{
 margin:0;
 min-height:100vh;
 background:var(--fondo);
 color:var(--texto);
 font-family:Arial,sans-serif;
 line-height:1.5;
}
header{
 background:linear-gradient(135deg,#111d35,#172744);
 padding:24px 20px;
 border-bottom:1px solid var(--borde);
 box-shadow:0 5px 22px rgba(0,0,0,.18);
}
header h1{
 color:#fff;
 margin:0;
 letter-spacing:.3px;
 font-size:clamp(22px,4vw,30px);
}
header p{color:var(--texto-suave)}
main{
 width:100%;
 max-width:1000px;
 margin:auto;
 padding:22px 18px;
}
.card{
 background:linear-gradient(145deg,var(--superficie),#101a2e);
 padding:21px;
 border:1px solid var(--borde);
 border-radius:17px;
 margin-bottom:18px;
 box-shadow:var(--sombra);
}
h2,h3{color:#e4edff;line-height:1.3}
h2{font-size:22px}
h3{font-size:18px}
p{overflow-wrap:anywhere}
label{color:#dce6f8;font-weight:500}
input,select,button{
 width:100%;
 min-height:46px;
 padding:12px 14px;
 margin:8px 0;
 border:1px solid var(--borde);
 border-radius:11px;
 font-size:15px;
 font-family:inherit;
}
input,select{
 background:#0c1528;
 color:var(--texto);
}
input::placeholder{color:#8493ad}
input:focus,select:focus{
 outline:2px solid rgba(57,120,237,.35);
 border-color:var(--azul);
}
input[type="checkbox"],input[type="radio"]{
 width:auto;
 min-height:auto;
 accent-color:var(--azul);
}
button{
 background:linear-gradient(135deg,var(--azul),#285bc4);
 color:#fff;
 border:1px solid #4b83ed;
 font-weight:bold;
 cursor:pointer;
 transition:background .2s,transform .2s,box-shadow .2s;
}
button:hover{
 background:var(--azul-hover);
 box-shadow:0 5px 16px rgba(57,120,237,.22);
}
button:active{transform:scale(.99)}
a{color:#83b5ff;text-decoration:none}
a:hover{color:#c2dcff;text-decoration:underline}
small,.muted{color:var(--texto-suave)}
.cita{
 border-bottom:1px solid var(--borde);
 padding:14px 0;
}
.dia{
 display:flex;
 align-items:center;
 gap:10px;
 margin:8px 0;
}
.dia input{width:auto;margin:0}
.dia label{display:flex;align-items:center;gap:10px}
:focus-visible{
 outline:2px solid var(--azul);
 outline-offset:3px;
}
@media(max-width:600px){
 header{padding:19px 16px}
 main{padding:15px 12px}
 .card{padding:17px;border-radius:14px}
 input,select,button{font-size:16px}
}

/* Presentación del panel principal */
.dashboard-header{
 position:relative;
 padding:30px 22px;
 background:linear-gradient(125deg,#101c35,#1b3154);
}
.dashboard-header h1{font-size:clamp(25px,5vw,34px)}
.dashboard-tag{
 display:inline-block;
 margin-top:12px;
 padding:5px 11px;
 border:1px solid #405d88;
 border-radius:30px;
 color:#a9c7f5;
 font-size:11px;
 letter-spacing:1.3px;
}
.dashboard-summary h2,.dashboard-actions h2{margin-top:0}
.stats-grid{
 display:grid;
 grid-template-columns:repeat(3,minmax(0,1fr));
 gap:12px;
 margin:18px 0;
}
.stat{
 min-width:0;
 padding:17px 12px;
 background:#182744;
 border:1px solid #304361;
 border-radius:13px;
}
.stat span,.income-panel span{
 display:block;
 color:#aabbd5;
 font-size:13px;
}
.stat strong{
 display:block;
 margin-top:8px;
 color:#fff;
 font-size:27px;
}
.income-panel{
 margin-top:18px;
 padding:18px;
 border:1px solid #665638;
 border-radius:13px;
 background:linear-gradient(120deg,#292719,#1b2030);
}
.income-panel strong{
 display:block;
 margin-top:7px;
 color:#e4c77e;
 font-size:30px;
}
.dashboard-actions a{
 display:block;
 padding:13px 15px;
 margin:10px 0;
 background:#182744;
 border:1px solid #304361;
 border-radius:11px;
}
.dashboard-qr{
 display:block;
 width:220px;
 max-width:100%;
 padding:12px;
 margin:16px auto;
 background:#fff;
 border-radius:13px;
}
@media(max-width:480px){
 .stats-grid{gap:8px}
 .stat{padding:13px 8px}
 .stat span{font-size:11px}
 .stat strong{font-size:23px}
 .income-panel strong{font-size:27px}
}
.servicio-publico{padding:14px 0;border-bottom:1px solid var(--borde)}
.selector-servicio{cursor:pointer;border:1px solid transparent;border-radius:12px;padding:14px}
.selector-servicio.seleccionado{border-color:var(--azul);background:rgba(57,120,237,.10)}
.servicio-publico h3{margin:8px 0 4px}
.servicio-publico p{margin:4px 0;color:var(--texto-suave)}
.servicio-fotos{display:flex;gap:9px;overflow-x:auto;padding:4px 0}
.servicio-fotos img{width:112px;height:90px;object-fit:cover;border-radius:11px;border:1px solid var(--borde)}
.form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.form-grid>div{min-width:0}
textarea{width:100%;min-height:100px;padding:12px;background:#0c1528;color:var(--texto);border:1px solid var(--borde);border-radius:11px;font:inherit}
input[type=file]{padding:9px;background:#0c1528;color:var(--texto)}
@media(max-width:600px){.form-grid{grid-template-columns:1fr}}
</style>
"""

def db():
    os.makedirs(os.path.dirname(os.path.abspath(DB)), exist_ok=True)
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=10000")
    con.execute("PRAGMA foreign_keys=ON")
    return con

def agregar_columna(con, tabla, columna, definicion):
    existentes = [r["name"] for r in con.execute(f"PRAGMA table_info({tabla})")]
    if columna not in existentes:
        con.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}")

def preparar():
    con = db()

    con.execute("""
        CREATE TABLE IF NOT EXISTS borradores_negocio(
            token TEXT PRIMARY KEY,
            nombre TEXT NOT NULL,
            telefono TEXT DEFAULT '',
            apertura TEXT NOT NULL,
            cierre TEXT NOT NULL,
            dias_laborales TEXT NOT NULL,
            servicios_json TEXT NOT NULL,
            creado TEXT NOT NULL,
            actualizado TEXT NOT NULL
        )
    """)

    con.execute("""
    CREATE TABLE IF NOT EXISTS configuracion(
        id INTEGER PRIMARY KEY CHECK(id=1),
        nombre TEXT NOT NULL,
        telefono TEXT DEFAULT '',
        apertura TEXT DEFAULT '09:00',
        cierre TEXT DEFAULT '20:00'
    )""")

    con.execute("""
    INSERT OR IGNORE INTO configuracion(id,nombre,telefono,apertura,cierre)
    VALUES(1,'Mi negocio','','09:00','20:00')
    """)

    agregar_columna(con, "configuracion", "dias_laborales",
                    "TEXT DEFAULT '0,1,2,3,4,5,6'")

    cfg = con.execute("""
        SELECT nombre,telefono,apertura,cierre,dias_laborales
        FROM configuracion WHERE id=1
    """).fetchone()

    con.execute("""
    CREATE TABLE IF NOT EXISTS negocios(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nombre TEXT NOT NULL,
        telefono TEXT DEFAULT '',
        apertura TEXT DEFAULT '09:00',
        cierre TEXT DEFAULT '20:00',
        dias_laborales TEXT DEFAULT '0,1,2,3,4,5,6',
        slug TEXT UNIQUE NOT NULL,
        creado TEXT DEFAULT CURRENT_TIMESTAMP
    )""")

    con.execute("""
    INSERT OR IGNORE INTO negocios
    (id,nombre,telefono,apertura,cierre,dias_laborales,slug)
    VALUES(1,?,?,?,?,?,'mi-negocio')
    """, (
        cfg["nombre"], cfg["telefono"] or "",
        cfg["apertura"] or "09:00",
        cfg["cierre"] or "20:00",
        cfg["dias_laborales"] or "0,1,2,3,4,5,6"
    ))

    con.execute("""
    CREATE TABLE IF NOT EXISTS servicios(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nombre TEXT NOT NULL,
        duracion INTEGER NOT NULL,
        precio REAL NOT NULL
    )""")
    agregar_columna(con, "servicios", "business_id", "INTEGER DEFAULT 1")
    agregar_columna(con, "servicios", "descripcion", "TEXT DEFAULT ''")
    agregar_columna(con, "servicios", "imagenes", "TEXT DEFAULT '[]'")

    con.execute("""
    CREATE TABLE IF NOT EXISTS citas(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cliente TEXT NOT NULL,
        telefono TEXT NOT NULL,
        servicio_id INTEGER NOT NULL,
        inicio TEXT NOT NULL,
        fin TEXT NOT NULL,
        estado TEXT DEFAULT 'Confirmada'
    )""")
    agregar_columna(con, "citas", "business_id", "INTEGER DEFAULT 1")

    con.execute("""
    CREATE TABLE IF NOT EXISTS administradores(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        usuario TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL
    )""")
    agregar_columna(con, "administradores", "business_id", "INTEGER DEFAULT 1")
    agregar_columna(con, "administradores", "is_superadmin", "INTEGER DEFAULT 0")

    con.execute("UPDATE servicios SET business_id=1 WHERE business_id IS NULL")
    con.execute("UPDATE citas SET business_id=1 WHERE business_id IS NULL")
    con.execute("UPDATE administradores SET business_id=1 WHERE business_id IS NULL")

    con.execute("""
        UPDATE administradores SET is_superadmin=1
        WHERE id=(SELECT MIN(id) FROM administradores)
    """)

    # Mantener el acceso de superadministrador de la cuenta propietaria.
    con.execute("""
        UPDATE administradores SET is_superadmin=1
        WHERE usuario=?
    """, ("Jassiel96",))

    total = con.execute("SELECT COUNT(*) FROM servicios WHERE business_id=1").fetchone()[0]
    if total == 0:
        con.executemany("""
            INSERT INTO servicios(nombre,duracion,precio,business_id)
            VALUES(?,?,?,1)
        """, [
            ("Corte de cabello",30,100),
            ("Corte y barba",45,150),
            ("Servicio completo",60,200)
        ])

    con.execute("""
        CREATE TABLE IF NOT EXISTS suscripciones(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            business_id INTEGER NOT NULL UNIQUE,
            plan TEXT NOT NULL DEFAULT 'mensual',
            estado TEXT NOT NULL DEFAULT 'activa',
            fecha_inicio TEXT NOT NULL,
            fecha_fin TEXT NOT NULL,
            FOREIGN KEY(business_id) REFERENCES negocios(id)
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS historial_suscripciones(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            business_id INTEGER NOT NULL,
            evento TEXT NOT NULL,
            plan TEXT,
            detalle TEXT,
            fecha TEXT NOT NULL
        )
    """)

    ahora_sin_plan = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for negocio_sin_plan in con.execute("SELECT id FROM negocios").fetchall():
        con.execute("""
            INSERT OR IGNORE INTO suscripciones
            (business_id,plan,estado,fecha_inicio,fecha_fin)
            VALUES(?, 'mensual', 'pendiente', ?, ?)
        """, (negocio_sin_plan["id"], ahora_sin_plan, ahora_sin_plan))

    con.execute("CREATE INDEX IF NOT EXISTS idx_historial_suscripciones ON historial_suscripciones(business_id,fecha)")

    con.execute("CREATE INDEX IF NOT EXISTS idx_citas_negocio ON citas(business_id,inicio)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_servicios_negocio ON servicios(business_id)")
    con.commit()
    con.close()

def requiere_login(func):
    @wraps(func)
    def protegida(*args, **kwargs):
        if "admin_id" not in session:
            return redirect("/login")
        if not session.get("is_superadmin"):
            if not suscripcion_activa(session.get("business_id")):
                return redirect("/suscripcion-vencida")
        return func(*args, **kwargs)
    return protegida

def requiere_superadmin(func):
    @wraps(func)
    @requiere_login
    def protegida(*args, **kwargs):
        if not session.get("is_superadmin"):
            return "Acceso no autorizado", 403
        return func(*args, **kwargs)
    return protegida

def negocio_actual():
    con = db()
    negocio = con.execute(
        "SELECT * FROM negocios WHERE id=?",
        (session.get("business_id", 1),)
    ).fetchone()
    con.close()
    return negocio

def obtener_negocio(slug=None):
    con = db()
    if slug:
        negocio = con.execute(
            "SELECT * FROM negocios WHERE slug=?", (slug,)
        ).fetchone()
    else:
        negocio = con.execute(
            "SELECT * FROM negocios WHERE id=1"
        ).fetchone()
    con.close()
    return negocio

def url_publica(negocio):
    if negocio["id"] == 1:
        return "/"
    return "/b/" + negocio["slug"]

DIAS = [
    ("0","Lunes"),("1","Martes"),("2","Miércoles"),
    ("3","Jueves"),("4","Viernes"),("5","Sábado"),
    ("6","Domingo")
]

def crear_pagina_publica(negocio):
    con = db()
    servicios = con.execute("""
        SELECT id,nombre,duracion,precio,descripcion,imagenes FROM servicios
        WHERE business_id=? ORDER BY id
    """, (negocio["id"],)).fetchall()
    con.close()
    base_publica = os.environ.get("CITA_PRO_BASE_URL", "").strip().rstrip("/")
    if not base_publica:
        base_publica = request.url_root.rstrip("/")
    url_qr = base_publica + url_publica(negocio)
    compartir_qr = "https://wa.me/?text=" + quote(
        "Reserva tu cita aquí: " + url_qr, safe=""
    )

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{{negocio.nombre}} - CITA PRO</title>
    {{estilo|safe}}
    </head><body>
    <header>
      <h1>{{negocio.nombre}}</h1>
      <p>Agenda tu cita fácilmente</p>
    </header>
    <main>
    <div class="card">
      <h2>Reservar una cita</h2>
      {% with mensajes=get_flashed_messages() %}
        {% for m in mensajes %}<p>{{m}}</p>{% endfor %}
      {% endwith %}

      {% if servicios %}
      <section class="servicios-publicos">
        <h2>Servicios disponibles</h2>
        {% for s in servicios %}
          <article class="servicio-publico selector-servicio" data-servicio-id="{{s.id}}" tabindex="0" role="button" aria-label="Seleccionar {{s.nombre}}">
            {% set fotos = s.imagenes|from_json %}
            {% if fotos %}<div class="servicio-fotos">{% for foto in fotos %}<img src="{{url_for('servicio_foto', filename=foto)}}" alt="{{s.nombre}}" loading="lazy">{% endfor %}</div>{% endif %}
            <h3>{{s.nombre}}</h3>
            {% if s.descripcion %}<p>{{s.descripcion}}</p>{% endif %}
            <small>{{s.duracion}} min · ${{"%.2f"|format(s.precio)}} MXN</small>
          </article>
        {% endfor %}
      </section>
      <form id="form-reserva" method="POST" action="{{accion}}"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}">
        <label>Nombre completo</label>
        <input name="cliente" required maxlength="100" placeholder="Tu nombre">

        <label>WhatsApp</label>
        <input name="telefono" required maxlength="20" placeholder="Tu teléfono">

        <label>Servicio</label>
        <select name="servicio" id="servicio" required>
          <option value="">Selecciona un servicio</option>
          {% for s in servicios %}
          <option value="{{s.id}}">
            {{s.nombre}} — {{s.duracion}} minutos — ${{"%.2f"|format(s.precio)}}
          </option>
          {% endfor %}
        </select>

        <label>Fecha</label>
        <input type="date" name="fecha" id="fecha"
               min="{{hoy}}" required>

        <label>Horarios disponibles</label>
        <select name="hora" id="hora" required>
          <option value="">Primero selecciona servicio y fecha</option>
        </select>
        <p id="estado" class="muted"></p>
        <button>Confirmar mi cita</button>
      </form>
      {% else %}
      <p>Este negocio todavía no tiene servicios registrados.</p>
      {% endif %}
    </div>
    <p class="muted">Horario de atención: {{negocio.apertura}} a {{negocio.cierre}}</p>
    <p>¿Administras este negocio? <a href="/login">Acceso de propietario</a></p>
    </main>

    <script>
    const servicio = document.getElementById("servicio");
    const fecha = document.getElementById("fecha");
    const hora = document.getElementById("hora");
    const estado = document.getElementById("estado");

    async function cargarHorarios() {
      hora.innerHTML = '<option value="">Consultando disponibilidad...</option>';
      if (!servicio.value || !fecha.value) {
        hora.innerHTML = '<option value="">Selecciona servicio y fecha</option>';
        return;
      }
      try {
        const respuesta = await fetch(
          "{{disponibilidad}}" +
          "?servicio=" + encodeURIComponent(servicio.value) +
          "&fecha=" + encodeURIComponent(fecha.value)
        );
        const datos = await respuesta.json();
        hora.innerHTML = "";
        if (!datos.horarios || datos.horarios.length === 0) {
          hora.innerHTML = '<option value="">No hay horarios disponibles</option>';
          estado.textContent = "Prueba con otra fecha.";
          return;
        }
        hora.innerHTML = '<option value="">Selecciona una hora</option>';
        datos.horarios.forEach(h => {
          const op = document.createElement("option");
          op.value = h;
          op.textContent = h;
          hora.appendChild(op);
        });
        estado.textContent = "Horarios disponibles actualizados.";
      } catch(e) {
        hora.innerHTML = '<option value="">No se pudo consultar</option>';
        estado.textContent = "Intenta nuevamente.";
      }
    }
    if (servicio && fecha && hora && estado) {
      const tarjetas = document.querySelectorAll(".selector-servicio");
      const marcarTarjeta = () => {
        tarjetas.forEach(t => t.classList.toggle("seleccionado", t.dataset.servicioId === servicio.value));
      };
      servicio.addEventListener("change", () => { marcarTarjeta(); cargarHorarios(); });
      fecha.addEventListener("change", cargarHorarios);
      tarjetas.forEach(t => {
        const elegir = () => {
          servicio.value = t.dataset.servicioId;
          marcarTarjeta();
          cargarHorarios();
          document.getElementById("form-reserva")?.scrollIntoView({behavior:"smooth", block:"start"});
        };
        t.addEventListener("click", elegir);
        t.addEventListener("keydown", e => {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); elegir(); }
        });
      });
    }
    </script>
    </body></html>
    """,
    negocio=negocio,
    servicios=servicios,
    estilo=ESTILO,
    hoy=datetime.now().strftime("%Y-%m-%d"),
    accion="/reservar/" + negocio["slug"],
    disponibilidad="/disponibilidad/" + negocio["slug"]
    )

@app.route("/")
def inicio():
    negocio = obtener_negocio()
    if not negocio:
        return "Negocio no encontrado", 404
    if not suscripcion_activa(negocio["id"]):
        if "admin_id" not in session:
            return redirect("/preparar")
        return "Agenda temporalmente no disponible. Contacta al negocio.", 403
    return crear_pagina_publica(negocio)

@app.route("/b/<slug>")
def public_business(slug):
    negocio = obtener_negocio(slug)
    if not negocio:
        return "Negocio no encontrado", 404
    if not suscripcion_activa(negocio["id"]):
        return "Agenda temporalmente no disponible. Contacta al negocio.", 403
    return crear_pagina_publica(negocio)

def calcular_horarios(negocio, servicio_id, fecha):
    try:
        dia = datetime.strptime(fecha, "%Y-%m-%d").date()
        sid = int(servicio_id)
    except (ValueError, TypeError):
        return []

    if str(dia.weekday()) not in (negocio["dias_laborales"] or "").split(","):
        return []

    con = db()
    servicio = con.execute("""
        SELECT duracion FROM servicios
        WHERE id=? AND business_id=?
    """, (sid, negocio["id"])).fetchone()

    if not servicio:
        con.close()
        return []

    citas = con.execute("""
        SELECT inicio,fin FROM citas
        WHERE business_id=? AND estado='Confirmada'
        AND inicio < ? AND fin > ?
    """, (
        negocio["id"],
        datetime.combine(dia, datetime.max.time()).isoformat(),
        datetime.combine(dia, datetime.min.time()).isoformat()
    )).fetchall()
    con.close()

    apertura = datetime.strptime(negocio["apertura"], "%H:%M")
    cierre = datetime.strptime(negocio["cierre"], "%H:%M")
    duracion = timedelta(minutes=servicio["duracion"])

    ocupadas = [
        (datetime.fromisoformat(c["inicio"]), datetime.fromisoformat(c["fin"]))
        for c in citas
    ]

    inicio = datetime.combine(dia, apertura.time())
    limite = datetime.combine(dia, cierre.time())
    ahora = datetime.now()
    disponibles = []

    while inicio + duracion <= limite:
        fin = inicio + duracion
        ocupado = any(inicio < hasta and fin > desde for desde, hasta in ocupadas)

        if not ocupado and inicio > ahora:
            disponibles.append(inicio.strftime("%H:%M"))

        inicio += timedelta(minutes=15)

    return disponibles

def suscripcion_activa(business_id):
    con = db()
    try:
        suscripcion = con.execute("""
            SELECT estado, fecha_fin
            FROM suscripciones
            WHERE business_id=?
        """, (business_id,)).fetchone()

        if not suscripcion or suscripcion["estado"] != "activa":
            return False

        vencimiento = datetime.fromisoformat(suscripcion["fecha_fin"])
        return vencimiento > datetime.now()
    except (ValueError, TypeError):
        return False
    finally:
        con.close()


@app.route("/disponibilidad/<slug>")
def disponibilidad(slug):
    negocio = obtener_negocio(slug)
    if not negocio:
        return jsonify({"horarios": []}), 404

    if not suscripcion_activa(negocio["id"]):
        return jsonify({
            "horarios": [],
            "mensaje": "Este negocio no tiene una suscripción activa."
        }), 403

    horarios = calcular_horarios(
        negocio,
        request.args.get("servicio"),
        request.args.get("fecha")
    )
    return jsonify({"horarios": horarios})

@app.route("/reservar", defaults={"slug": None}, methods=["POST"])
@app.route("/reservar/<slug>", methods=["POST"])
def reservar(slug):
    negocio = obtener_negocio(slug)
    if not negocio:
        return "Negocio no encontrado", 404

    if not suscripcion_activa(negocio["id"]):
        return "Este negocio no tiene una suscripción activa. Contacta al administrador.", 403

    con = db()
    try:
        cliente = request.form.get("cliente", "").strip()
        telefono = request.form.get("telefono", "").strip()
        sid = int(request.form.get("servicio", "0"))
        fecha = request.form.get("fecha", "")
        hora = request.form.get("hora", "")

        inicio = datetime.strptime(fecha + "T" + hora, "%Y-%m-%dT%H:%M")

        servicio = con.execute("""
            SELECT duracion FROM servicios
            WHERE id=? AND business_id=?
        """, (sid, negocio["id"])).fetchone()

        if not cliente or not telefono or not servicio:
            raise ValueError("Completa todos los datos.")

        fin = inicio + timedelta(minutes=servicio["duracion"])

        if inicio <= datetime.now():
            raise ValueError("Selecciona una fecha futura.")

        if str(inicio.weekday()) not in (negocio["dias_laborales"] or "").split(","):
            raise ValueError("El negocio no trabaja ese día.")

        apertura = datetime.strptime(negocio["apertura"], "%H:%M").time()
        cierre = datetime.strptime(negocio["cierre"], "%H:%M").time()

        if inicio.time() < apertura or fin.time() > cierre:
            raise ValueError("La cita está fuera del horario del negocio.")

        con.execute("BEGIN IMMEDIATE")

        choque = con.execute("""
            SELECT COUNT(*) FROM citas
            WHERE business_id=? AND estado='Confirmada'
            AND inicio < ? AND fin > ?
        """, (negocio["id"], fin.isoformat(), inicio.isoformat())).fetchone()[0]

        if choque:
            raise ValueError("Ese horario acaba de ocuparse. Elige otro.")

        con.execute("""
            INSERT INTO citas
            (cliente,telefono,servicio_id,inicio,fin,estado,business_id)
            VALUES(?,?,?,?,?,'Confirmada',?)
        """, (
            cliente[:100], telefono[:20], sid,
            inicio.isoformat(), fin.isoformat(), negocio["id"]
        ))

        con.commit()

        return render_template_string("""
        <!DOCTYPE html><html lang="es"><head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        {{estilo|safe}}</head><body><main>
        <div class="card">
        <h1>¡Cita confirmada!</h1>
        <h2>{{cliente}}</h2>
        <p>{{negocio}}</p>
        <p>Fecha: {{fecha}}</p>
        <p>Hora: {{hora}}</p>
        <a href="{{volver}}">Volver</a>
        </div></main></body></html>
        """, estilo=ESTILO, cliente=cliente, negocio=negocio["nombre"],
        fecha=inicio.strftime("%d/%m/%Y"),
        hora=inicio.strftime("%H:%M"), volver=url_publica(negocio))

    except (ValueError, TypeError, KeyError) as e:
        con.rollback()
        flash("No se pudo reservar: " + str(e))
        return redirect(url_publica(negocio))
    finally:
        con.close()

@app.route("/suscripcion-vencida")
def suscripcion_vencida():
    puede_pagar = (
        "admin_id" in session
        and not session.get("is_superadmin")
        and session.get("business_id") is not None
    )
    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Suscripción CITA PRO</title>{{estilo|safe}}</head>
    <body><header><h1>CITA PRO</h1></header><main><div class="card">
    <h2>Tu suscripción no está activa</h2>
    <p>Inscripción: <b>$100 MXN</b> pago único.</p>
    <p>Después de confirmar la inscripción, podrás autorizar un mes gratis.
    Al terminar, se cobrarán automáticamente <b>$100 MXN al mes</b>
    a la tarjeta autorizada. Puedes cancelar la suscripción desde Mercado Pago.</p>
    {% if puede_pagar %}
    <form method="POST" action="/mp/iniciar-inscripcion"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}">
      <label>Correo electrónico para tu suscripción</label>
      <input type="email" name="email" required placeholder="tucorreo@ejemplo.com">
      <p>Usa el mismo correo cuando Mercado Pago te pida autorizar la mensualidad.</p>
      <button>Continuar al pago de inscripción ($100)</button>
    </form>
    {% else %}
    <p><a href="/login">Inicia sesión como propietario</a> para continuar.</p>
    {% endif %}
    </div></main></body></html>
    """, estilo=ESTILO, puede_pagar=puede_pagar)



@app.route("/preparar", methods=["GET", "POST"])
def preparar_negocio_publico():
    """Permite configurar el negocio y sus servicios antes de crear la cuenta."""
    token = session.get("borrador_token")
    con = db()
    borrador = con.execute(
        "SELECT * FROM borradores_negocio WHERE token=?", (token,)
    ).fetchone() if token else None
    mensaje = ""

    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        telefono = request.form.get("telefono", "").strip()
        apertura = request.form.get("apertura", "09:00")
        cierre = request.form.get("cierre", "20:00")
        dias = request.form.getlist("dias_laborales")
        nombres = request.form.getlist("servicio_nombre")
        duraciones = request.form.getlist("servicio_duracion")
        precios = request.form.getlist("servicio_precio")
        descripciones = request.form.getlist("servicio_descripcion")
        try:
            desde = datetime.strptime(apertura, "%H:%M")
            hasta = datetime.strptime(cierre, "%H:%M")
            validos = {"0", "1", "2", "3", "4", "5", "6"}
            if not nombre or not telefono:
                raise ValueError("Completa el nombre y WhatsApp del negocio.")
            if desde >= hasta:
                raise ValueError("La hora de cierre debe ser posterior a la apertura.")
            if not dias or any(d not in validos for d in dias):
                raise ValueError("Selecciona al menos un día de atención.")
            servicios = []
            for n, d, pr, desc in zip(nombres, duraciones, precios, descripciones):
                n = n.strip()
                desc = desc.strip()
                if not n and not d and not pr and not desc:
                    continue
                duracion = int(d)
                precio = float(pr)
                if not n or not 5 <= duracion <= 480 or precio < 0:
                    raise ValueError("Revisa nombre, duración y precio de cada servicio.")
                servicios.append({"nombre": n[:100], "descripcion": desc[:1000], "duracion": duracion, "precio": precio})
            if not servicios:
                raise ValueError("Agrega al menos un servicio antes de continuar.")
            if len(servicios) > 10:
                raise ValueError("Puedes preparar hasta 10 servicios.")

            token = token or secrets.token_urlsafe(32)
            ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            con.execute("""
                INSERT INTO borradores_negocio
                (token,nombre,telefono,apertura,cierre,dias_laborales,servicios_json,creado,actualizado)
                VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(token) DO UPDATE SET
                    nombre=excluded.nombre, telefono=excluded.telefono,
                    apertura=excluded.apertura, cierre=excluded.cierre,
                    dias_laborales=excluded.dias_laborales,
                    servicios_json=excluded.servicios_json,
                    actualizado=excluded.actualizado
            """, (token, nombre[:100], telefono[:20], apertura, cierre,
                  ",".join(sorted(set(dias), key=int)), json.dumps(servicios, ensure_ascii=False),
                  ahora, ahora))
            con.commit()
            session["borrador_token"] = token
            con.close()
            return redirect("/registro")
        except (ValueError, TypeError) as e:
            mensaje = "No se pudo guardar. " + (str(e) or "Revisa los datos.")
            con.rollback()
            borrador = con.execute(
                "SELECT * FROM borradores_negocio WHERE token=?", (token,)
            ).fetchone() if token else None

    datos = dict(borrador) if borrador else {}
    try:
        servicios_actuales = json.loads(datos.get("servicios_json", "[]"))
    except (ValueError, TypeError):
        servicios_actuales = []
    con.close()
    filas = servicios_actuales + [{"nombre":"", "descripcion":"", "duracion":"", "precio":""}
                                  for _ in range(max(0, 3-len(servicios_actuales)))]
    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">{{estilo|safe}}
    <title>Prepara tu negocio - CITA PRO</title></head><body>
    <header><h1>CITA PRO</h1><p>Prepara tu agenda antes de registrarte</p></header>
    <main><div class="card"><h2>1. Datos y horario del negocio</h2><p>{{mensaje}}</p>
    <form method="POST"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}">
      <label>Nombre del negocio</label><input name="nombre" required maxlength="100" value="{{d.nombre or ''}}">
      <label>WhatsApp del negocio</label><input name="telefono" required maxlength="20" value="{{d.telefono or ''}}">
      <label>Hora de apertura</label><input type="time" name="apertura" required value="{{d.apertura or '09:00'}}">
      <label>Hora de cierre</label><input type="time" name="cierre" required value="{{d.cierre or '20:00'}}">
      <h3>Días de atención</h3>
      {% for numero,dia in dias %}<div class="dia"><label>
        <input type="checkbox" name="dias_laborales" value="{{numero}}" {% if numero in marcados %}checked{% endif %}>{{dia}}
      </label></div>{% endfor %}
      <h2>2. Servicios que ofrecerás</h2>
      <p class="muted">Agrega nombre, duración y precio. Puedes dejar filas vacías.</p>
      <div id="lista-servicios-borrador">
      {% for servicio in servicios %}<div class="card servicio-borrador">
        <label>Nombre del servicio</label><input name="servicio_nombre" maxlength="100" value="{{servicio.nombre}}">
        <label>Descripción</label><textarea name="servicio_descripcion" maxlength="1000">{{servicio.descripcion or ''}}</textarea>
        <label>Duración (minutos)</label><input type="number" name="servicio_duracion" min="5" max="480" value="{{servicio.duracion}}">
        <label>Precio (MXN)</label><input type="number" name="servicio_precio" min="0" step="0.01" value="{{servicio.precio}}">
      </div>{% endfor %}
      </div>
      <button type="button" id="agregar-servicio-borrador">Agregar otro servicio</button>
      <p class="muted">Puedes preparar hasta 10 servicios. Las fotografías se agregan después desde el panel del negocio.</p>
      <button type="submit">Guardar borrador y continuar al registro</button>
    </form>
    <script>
    (() => {
      const lista = document.getElementById("lista-servicios-borrador");
      const boton = document.getElementById("agregar-servicio-borrador");
      if (!lista || !boton) return;
      const actualizar = () => { boton.disabled = lista.querySelectorAll(".servicio-borrador").length >= 10; };
      boton.addEventListener("click", () => {
        if (lista.querySelectorAll(".servicio-borrador").length >= 10) return;
        const fila = document.createElement("div");
        fila.className = "card servicio-borrador";
        fila.innerHTML = '<label>Nombre del servicio</label><input name="servicio_nombre" maxlength="100"><label>Descripción</label><textarea name="servicio_descripcion" maxlength="1000"></textarea><label>Duración (minutos)</label><input type="number" name="servicio_duracion" min="5" max="480"><label>Precio (MXN)</label><input type="number" name="servicio_precio" min="0" step="0.01">';
        lista.appendChild(fila);
        actualizar();
      });
      actualizar();
    })();
    </script>
    </div><p class="muted">Tu agenda no será pública ni aceptará citas hasta completar la inscripción y autorizar la suscripción.</p>
    <p><a href="/login">Ya tengo una cuenta</a></p></main></body></html>
    """, estilo=ESTILO, mensaje=mensaje, d=datos, servicios=filas,
    dias=DIAS, marcados=(datos.get("dias_laborales", "").split(",") if datos else []))


@app.route("/registro", methods=["GET", "POST"])
def registro_publico():
    token = session.get("borrador_token")
    con = db()
    borrador = con.execute(
        "SELECT * FROM borradores_negocio WHERE token=?", (token,)
    ).fetchone() if token else None
    con.close()
    if not borrador:
        return redirect("/preparar")

    mensaje = ""
    if request.method == "POST":
        usuario = request.form.get("usuario", "").strip()
        password = request.form.get("password", "")
        email = request.form.get("email", "").strip().lower()
        con = db()
        try:
            if not usuario:
                raise ValueError("Escribe un nombre de usuario.")
            if len(password) < 8:
                raise ValueError("La contraseña debe tener al menos 8 caracteres.")
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                raise ValueError("Escribe un correo electrónico válido.")
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM administradores WHERE usuario=?", (usuario,)).fetchone():
                raise ValueError("Ese nombre de usuario ya está registrado.")
            borrador = con.execute(
                "SELECT * FROM borradores_negocio WHERE token=?", (token,)
            ).fetchone()
            if not borrador:
                raise ValueError("El borrador expiró. Vuelve a preparar tu negocio.")
            base = slugificar(borrador["nombre"])
            slug = base
            numero = 2
            while con.execute("SELECT 1 FROM negocios WHERE slug=?", (slug,)).fetchone():
                slug = base + "-" + str(numero)
                numero += 1
            from werkzeug.security import generate_password_hash
            cur = con.execute("""
                INSERT INTO negocios(nombre,telefono,apertura,cierre,dias_laborales,slug)
                VALUES(?,?,?,?,?,?)
            """, (borrador["nombre"], borrador["telefono"], borrador["apertura"],
                  borrador["cierre"], borrador["dias_laborales"], slug))
            business_id = cur.lastrowid
            admin_cur = con.execute("""
                INSERT INTO administradores(usuario,password_hash,business_id,is_superadmin)
                VALUES(?,?,?,0)
            """, (usuario, generate_password_hash(password), business_id))
            servicios = json.loads(borrador["servicios_json"])
            for servicio in servicios:
                con.execute("""
                    INSERT INTO servicios(nombre,duracion,precio,business_id,descripcion)
                    VALUES(?,?,?,?,?)
                """, (servicio["nombre"], int(servicio["duracion"]),
                      float(servicio["precio"]), business_id,
                      str(servicio.get("descripcion", ""))[:1000]))
            ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            con.execute("""
                INSERT INTO suscripciones(business_id,plan,estado,fecha_inicio,fecha_fin)
                VALUES(?, 'mensual', 'pendiente', ?, ?)
            """, (business_id, ahora, ahora))
            con.execute("DELETE FROM borradores_negocio WHERE token=?", (token,))
            con.commit()
            admin_id = admin_cur.lastrowid
            con.close()
            session.clear()
            session["admin_id"] = admin_id
            session["business_id"] = business_id
            session["is_superadmin"] = False
            return render_template_string("""
            <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8">
            <meta name="viewport" content="width=device-width,initial-scale=1">{{estilo|safe}}</head>
            <body><header><h1>CITA PRO</h1></header><main><div class="card">
            <h2>¡Cuenta creada!</h2><p>Tu negocio, horario y servicios quedaron guardados.</p>
            <p>Inscripción: <b>$100 MXN</b>, pago único.</p>
            <p>Después de confirmar la inscripción y autorizar la suscripción recurrente tendrás <b>un mes gratis</b>. Después se cobrarán automáticamente <b>$100 MXN al mes</b>.</p>
            <form method="POST" action="/mp/iniciar-inscripcion"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}"><input type="hidden" name="email" value="{{email}}"><button>Continuar al pago de inscripción ($100)</button></form>
            </div></main></body></html>
            """, estilo=ESTILO, email=email)
        except ValueError as e:
            if con.in_transaction:
                con.rollback()
            con.close()
            mensaje = str(e)
        except sqlite3.IntegrityError:
            if con.in_transaction:
                con.rollback()
            con.close()
            mensaje = "El usuario o los datos del negocio ya están registrados."
        except Exception:
            if con.in_transaction:
                con.rollback()
            con.close()
            raise

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">{{estilo|safe}}</head>
    <body><header><h1>CITA PRO</h1></header><main><div class="card">
    <h2>3. Crear tu cuenta</h2><p>Negocio preparado: <b>{{nombre}}</b></p>
    <p>Tu configuración y servicios se conservarán al registrarte.</p><p>{{mensaje}}</p>
    <form method="POST"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}"><label>Correo electrónico</label><input type="email" name="email" required>
    <label>Nombre de usuario</label><input name="usuario" required autocomplete="username">
    <label>Contraseña (mínimo 8 caracteres)</label><input type="password" name="password" required minlength="8" autocomplete="new-password">
    <button type="submit">Crear cuenta y continuar</button></form>
    <p><a href="/preparar">Volver a editar el negocio</a></p><p><a href="/login">Ya tengo una cuenta</a></p>
    </div></main></body></html>
    """, estilo=ESTILO, mensaje=mensaje, nombre=borrador["nombre"])



@app.route("/login", methods=["GET","POST"])
def login():
    mensaje = ""
    if request.method == "POST":
        usuario = request.form.get("usuario","").strip()
        password = request.form.get("password","")

        con = db()
        admin = con.execute("""
            SELECT id,password_hash,business_id,is_superadmin
            FROM administradores WHERE usuario=?
        """, (usuario,)).fetchone()
        con.close()

        from werkzeug.security import check_password_hash
        if admin and check_password_hash(admin["password_hash"], password):
            session.clear()
            session["admin_id"] = admin["id"]
            session["business_id"] = admin["business_id"]
            session["is_superadmin"] = bool(admin["is_superadmin"])
            return redirect("/dashboard")

        mensaje = "Usuario o contraseña incorrectos."

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}</head><body><header><h1>CITA PRO</h1></header>
    <main><div class="card"><h2>Acceso del propietario</h2>
    <p>{{mensaje}}</p>
    <form method="POST"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}">
    <label>Usuario</label><input name="usuario" required autocomplete="username">
    <label>Contraseña</label><input type="password" name="password" required autocomplete="current-password">
    <button>Iniciar sesión</button>
    </form>
    <p><a href="/preparar">Preparar mi negocio y registrarme</a></p>
    </div></main></body></html>
    """, estilo=ESTILO, mensaje=mensaje)

@app.route("/logout", methods=["POST"])
def logout():
    if "admin_id" not in session:
        return redirect("/login")
    session.clear()
    return redirect("/login")

@app.route("/dashboard")
@requiere_login
def dashboard():
    negocio = negocio_actual()
    con = db()
    total = con.execute(
        "SELECT COUNT(*) FROM citas WHERE business_id=?",
        (negocio["id"],)
    ).fetchone()[0]
    confirmadas = con.execute(
        "SELECT COUNT(*) FROM citas WHERE business_id=? AND estado='Confirmada'",
        (negocio["id"],)
    ).fetchone()[0]
    canceladas = con.execute(
        "SELECT COUNT(*) FROM citas WHERE business_id=? AND estado='Cancelada'",
        (negocio["id"],)
    ).fetchone()[0]
    ingresos = con.execute("""
        SELECT COALESCE(SUM(s.precio),0)
        FROM citas c JOIN servicios s ON s.id=c.servicio_id
        WHERE c.business_id=? AND c.estado='Confirmada'
    """, (negocio["id"],)).fetchone()[0]
    con.close()

    base_publica = os.environ.get("CITA_PRO_BASE_URL", "").strip().rstrip("/")
    if not base_publica:
        base_publica = request.url_root.rstrip("/")
    enlace_publico = base_publica + url_publica(negocio)

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}</head><body>
    <header class="dashboard-header"><h1>{{negocio.nombre}}</h1><p>Panel de control CITA PRO</p><span class="dashboard-tag">PANEL DE NEGOCIO</span></header>
    <main>
    <div class="card dashboard-summary"><h2>Resumen de actividad</h2>
    <div class="stats-grid">
    <div class="stat"><span>Total de citas</span><strong>{{total}}</strong></div>
    <div class="stat"><span>Confirmadas</span><strong>{{confirmadas}}</strong></div>
    <div class="stat"><span>Canceladas</span><strong>{{canceladas}}</strong></div>
    </div>
    <div class="income-panel"><span>Ingresos potenciales</span>
    <strong>${{"%.2f"|format(ingresos)}}</strong></div>
    </div>
    <div class="card dashboard-actions"><h2>Administrar negocio</h2>
    <p><a href="/admin">Ver reservaciones</a></p>
    <p><a href="/servicios">Administrar servicios</a></p>
    <p><a href="/configuracion">Configuración y días de trabajo</a></p>
    <p><a href="{{publico}}">Ver página para clientes</a></p>
    {% if qr_disponible %}
    <h2>QR para tus clientes</h2>
    <p>Escanea este código para reservar una cita.</p>
    <img class="dashboard-qr" src="/qr-publico.svg" alt="QR de reservas CITA PRO">
    <p><a href="/qr-publico.svg" download="CITA-PRO-QR.svg">Descargar QR en SVG</a></p>
    <p><button type="button" onclick="enviarQR()">Enviar QR</button></p>
    <p><button type="button" onclick="enviarEnlace()">Enviar enlace</button></p>
    <script>
    const enlacePublico = {{ enlace_publico|tojson }};
    const mensajeReserva = "Reserva tu cita aquí: " + enlacePublico;

    async function enviarEnlace() {
      if (navigator.share) {
        try {
          await navigator.share({
            title: "Reserva tu cita",
            text: mensajeReserva,
            url: enlacePublico
          });
        } catch (error) {
          if (error.name !== "AbortError") {
            alert("No se pudo abrir el menú para compartir.");
          }
        }
      } else {
        try {
          await navigator.clipboard.writeText(mensajeReserva);
          alert("Mensaje y enlace copiados. Ya puedes compartirlos.");
        } catch (error) {
          alert("Tu navegador no permite compartir automáticamente. Copia este enlace: " + enlacePublico);
        }
      }
    }

    async function enviarQR() {
      try {
        const respuesta = await fetch("/qr-publico.svg", {
          credentials: "same-origin"
        });
        if (!respuesta.ok) throw new Error("No se pudo obtener el QR.");

        const svg = await respuesta.text();
        const blobSVG = new Blob([svg], {
          type: "image/svg+xml;charset=utf-8"
        });
        const urlSVG = URL.createObjectURL(blobSVG);
        const imagen = new Image();

        await new Promise((resolve, reject) => {
          imagen.onload = resolve;
          imagen.onerror = reject;
          imagen.src = urlSVG;
        });

        const canvas = document.createElement("canvas");
        canvas.width = imagen.naturalWidth;
        canvas.height = imagen.naturalHeight;

        const contexto = canvas.getContext("2d");
        contexto.fillStyle = "#ffffff";
        contexto.fillRect(0, 0, canvas.width, canvas.height);
        contexto.drawImage(imagen, 0, 0);
        URL.revokeObjectURL(urlSVG);

        const png = await new Promise(resolve =>
          canvas.toBlob(resolve, "image/png")
        );
        if (!png) throw new Error("No se pudo convertir el QR.");

        const archivo = new File(
          [png], "CITA-PRO-QR.png", {type: "image/png"}
        );

        if (navigator.share && navigator.canShare &&
            navigator.canShare({files: [archivo]})) {
          await navigator.share({
            files: [archivo],
            title: "QR de reservas CITA PRO",
            text: mensajeReserva
          });
        } else {
          const urlPNG = URL.createObjectURL(png);
          const descarga = document.createElement("a");
          descarga.href = urlPNG;
          descarga.download = "CITA-PRO-QR.png";
          descarga.click();
          setTimeout(() => URL.revokeObjectURL(urlPNG), 1000);
          alert("Tu teléfono no permite compartir imágenes directamente. El QR se descargó para que puedas adjuntarlo.");
        }
      } catch (error) {
        if (error.name !== "AbortError") {
          alert("No se pudo preparar o compartir el QR. Inténtalo nuevamente.");
        }
      }
    }
    </script>
    {% endif %}
    {% if superadmin %}
    <p><a href="/negocios">Administrar otros negocios</a></p>
    <p><a href="/suscripciones">Administrar suscripciones</a></p>
    {% endif %}
    <form method="POST" action="/logout"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}"><button>Cerrar sesión</button></form>
    </div></main></body></html>
    """, estilo=ESTILO, negocio=negocio, total=total,
    confirmadas=confirmadas, canceladas=canceladas,
    ingresos=ingresos, publico=url_publica(negocio),
    qr_disponible=suscripcion_activa(negocio["id"]),
    enlace_publico=enlace_publico,
    superadmin=session.get("is_superadmin"))

@app.route("/qr-publico.svg")
@requiere_login
def qr_publico_svg():
    negocio = negocio_actual()
    if not negocio or not suscripcion_activa(negocio["id"]):
        return "QR no disponible: suscripción inactiva", 403

    base_publica = os.environ.get("CITA_PRO_BASE_URL", "").strip().rstrip("/")
    if not base_publica:
        base_publica = request.url_root.rstrip("/")
    destino = base_publica + url_publica(negocio)

    codigo = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4
    )
    codigo.add_data(destino)
    codigo.make(fit=True)
    imagen = codigo.make_image(image_factory=SvgPathImage)

    salida = BytesIO()
    imagen.save(salida)
    salida.seek(0)
    return send_file(
        salida,
        mimetype="image/svg+xml",
        download_name="CITA-PRO-QR.svg"
    )


@app.route("/configuracion", methods=["GET","POST"])
@requiere_login
def configuracion():
    con = db()
    negocio_id = session["business_id"]
    mensaje = ""

    if request.method == "POST":
        nombre = request.form.get("nombre","").strip()
        telefono = request.form.get("telefono","").strip()
        apertura = request.form.get("apertura","")
        cierre = request.form.get("cierre","")
        dias = request.form.getlist("dias_laborales")

        try:
            desde = datetime.strptime(apertura,"%H:%M")
            hasta = datetime.strptime(cierre,"%H:%M")
            validos = {"0","1","2","3","4","5","6"}
            dias = sorted(set(dias), key=int)

            if not nombre or desde >= hasta:
                raise ValueError()
            if not dias or any(d not in validos for d in dias):
                raise ValueError()

            texto = ",".join(dias)
            con.execute("""
                UPDATE negocios SET nombre=?,telefono=?,apertura=?,
                cierre=?,dias_laborales=? WHERE id=?
            """, (nombre[:100],telefono[:20],apertura,cierre,texto,negocio_id))

            if negocio_id == 1:
                con.execute("""
                    UPDATE configuracion SET nombre=?,telefono=?,
                    apertura=?,cierre=?,dias_laborales=? WHERE id=1
                """, (nombre[:100],telefono[:20],apertura,cierre,texto))

            con.commit()
            mensaje = "Configuración guardada correctamente."
        except ValueError:
            mensaje = "Revisa el nombre, horario y días seleccionados."

    negocio = con.execute(
        "SELECT * FROM negocios WHERE id=?", (negocio_id,)
    ).fetchone()
    con.close()
    dias_marcados = (negocio["dias_laborales"] or "").split(",")

    return render_template_string("""
    <!DOCTYPE html>
    <html lang="es">
    <head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}
    <style>
    .config-header {
        text-align:center;
        padding:28px 18px;
    }
    .config-header h1 {
        margin:0;
        font-size:clamp(23px,5vw,32px);
    }
    .config-header p {
        color:var(--texto-suave);
        margin:8px 0 0;
    }
    .config-main {
        width:min(100% - 28px,650px);
        margin:24px auto 40px;
    }
    .config-card {
        background:var(--superficie);
        border:1px solid var(--borde);
        border-radius:20px;
        padding:22px;
        box-shadow:0 12px 35px rgba(0,0,0,.18);
    }
    .config-section-title {
        margin:0 0 6px;
        font-size:20px;
    }
    .config-description {
        color:var(--texto-suave);
        font-size:14px;
        margin:0 0 22px;
    }
    .config-field {
        margin-bottom:18px;
    }
    .config-field label {
        display:block;
        margin-bottom:8px;
        font-weight:600;
    }
    .config-field input {
        width:100%;
        box-sizing:border-box;
    }
    .config-hours {
        display:grid;
        grid-template-columns:1fr 1fr;
        gap:14px;
    }
    .config-days {
        display:grid;
        grid-template-columns:repeat(4,minmax(0,1fr));
        gap:10px;
        margin:14px 0 24px;
    }
    .config-day {
        display:flex;
        align-items:center;
        justify-content:center;
        gap:7px;
        padding:12px 5px;
        border:1px solid var(--borde);
        border-radius:12px;
        background:var(--superficie2);
        font-size:13px;
        cursor:pointer;
    }
    .config-day input {
        width:16px;
        height:16px;
        margin:0;
        accent-color:var(--azul);
    }
    .config-save {
        width:100%;
        padding:15px;
        font-size:16px;
        font-weight:700;
    }
    .config-message {
        padding:12px;
        margin:14px 0;
        border-radius:10px;
        background:var(--superficie2);
        color:var(--texto);
    }
    .config-back {
        display:block;
        text-align:center;
        margin-top:22px;
        color:var(--texto-suave);
        text-decoration:none;
    }
    @media(max-width:420px) {
        .config-card {padding:17px;}
        .config-days {grid-template-columns:repeat(2,minmax(0,1fr));}
    }
    </style>
    </head>
    <body>
    <header class="config-header">
        <h1>Configuración del negocio</h1>
        <p>Administra la información y los horarios de atención</p>
    </header>
    <main class="config-main">
    <div class="config-card">
        <h2 class="config-section-title">Información general</h2>
        <p class="config-description">
            Mantén actualizados los datos de tu establecimiento.
        </p>

        {% if mensaje %}
        <div class="config-message" role="status">{{mensaje}}</div>
        {% endif %}

        <form method="POST">
        <input type="hidden" name="_csrf_token" value="{{ csrf_token() }}">

        <div class="config-field">
            <label for="nombre">Nombre del negocio</label>
            <input id="nombre" name="nombre"
                   value="{{n.nombre}}" required maxlength="100">
        </div>

        <div class="config-field">
            <label for="telefono">WhatsApp de contacto</label>
            <input id="telefono" name="telefono"
                   value="{{n.telefono}}" maxlength="20">
        </div>

        <h3>Horario de atención</h3>
        <p class="config-description">
            Define a qué hora comienza y termina tu jornada.
        </p>

        <div class="config-hours">
            <div class="config-field">
                <label for="apertura">Hora de apertura</label>
                <input id="apertura" type="time" name="apertura"
                       value="{{n.apertura}}" required>
            </div>
            <div class="config-field">
                <label for="cierre">Hora de cierre</label>
                <input id="cierre" type="time" name="cierre"
                       value="{{n.cierre}}" required>
            </div>
        </div>

        <h3>Días de atención</h3>
        <p class="config-description">
            Selecciona los días en los que recibes reservaciones.
        </p>

        <div class="config-days">
        {% for numero,dia in dias %}
            <label class="config-day">
                <input type="checkbox" name="dias_laborales"
                       value="{{numero}}"
                       {% if numero in marcados %}checked{% endif %}>
                {{dia}}
            </label>
        {% endfor %}
        </div>

        <button class="config-save" type="submit">
            Guardar cambios
        </button>
        </form>
    </div>

    <a class="config-back" href="/dashboard">← Volver al panel</a>
    </main>
    </body>
    </html>
    """, estilo=ESTILO, n=negocio, dias=DIAS,
    marcados=dias_marcados, mensaje=mensaje)

@app.route("/admin")
@requiere_login
def admin():
    con = db()
    citas = con.execute("""
        SELECT c.id,c.cliente,c.telefono,s.nombre,c.inicio,c.estado
        FROM citas c JOIN servicios s ON s.id=c.servicio_id
        WHERE c.business_id=? ORDER BY c.inicio DESC
    """, (session["business_id"],)).fetchall()
    con.close()

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}</head><body><header><h1>Reservaciones</h1></header>
    <main><div class="card"><h2>Citas registradas: {{citas|length}}</h2>
    {% for c in citas %}
    <div class="cita">
    <b>{{c.cliente}}</b><br>{{c.nombre}}<br>
    {{c.inicio[8:10]}}/{{c.inicio[5:7]}}/{{c.inicio[0:4]}} — {{c.inicio[11:16]}}<br>
    WhatsApp: {{c.telefono}}<br>Estado: {{c.estado}}
    {% if c.estado == 'Confirmada' %}
    <form method="POST" action="/cancelar/{{c.id}}"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}">
    <button style="background:#b91c1c">Cancelar cita</button>
    </form>{% endif %}
    </div>
    {% else %}<p>Aún no hay reservaciones.</p>{% endfor %}
    </div><a href="/dashboard">Volver al panel</a></main></body></html>
    """, estilo=ESTILO, citas=citas)

@app.route("/servicios", methods=["GET","POST"])
@requiere_login
def administrar_servicios():
    con = db()
    mensaje = ""
    negocio_id = session["business_id"]
    fotos = []

    if request.method == "POST":
        try:
            nombre = request.form.get("nombre", "").strip()
            descripcion = request.form.get("descripcion", "").strip()
            duracion = int(request.form.get("duracion", "0"))
            precio = float(request.form.get("precio", "-1"))
            if not nombre or not 5 <= duracion <= 480 or precio < 0:
                raise ValueError("Revisa nombre, duración y precio.")
            fotos = guardar_fotos_servicio(request.files.getlist("fotos"))
            con.execute("""
                INSERT INTO servicios(nombre,duracion,precio,business_id,descripcion,imagenes)
                VALUES(?,?,?,?,?,?)
            """, (nombre[:100], duracion, precio, negocio_id,
                  descripcion[:1000], json.dumps(fotos)))
            con.commit()
            mensaje = "Servicio agregado correctamente."
            fotos = []  # Ya pertenecen al registro confirmado.
        except (ValueError, TypeError) as e:
            con.rollback()
            eliminar_fotos_servicio(fotos)
            fotos = []
            mensaje = str(e) or "Revisa los datos ingresados."
        except Exception:
            con.rollback()
            eliminar_fotos_servicio(fotos)
            fotos = []
            app.logger.exception("Error al guardar un servicio")
            mensaje = "No se pudo guardar el servicio. Inténtalo de nuevo."

    servicios = con.execute("""
        SELECT * FROM servicios WHERE business_id=? ORDER BY id
    """, (negocio_id,)).fetchall()
    con.close()

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Servicios | CITA PRO</title>{{estilo|safe}}</head><body>
    <header><h1>Servicios del negocio</h1><p>Administra lo que ofreces a tus clientes</p></header>
    <main><div class="card"><h2>Agregar servicio</h2><p role="status">{{mensaje}}</p>
    <form method="POST" enctype="multipart/form-data"><input type="hidden" name="_csrf_token" value="{{csrf_token()}}">
    <label>Nombre del servicio</label><input name="nombre" required maxlength="100" placeholder="Ej. Consulta inicial">
    <label>Descripción</label><textarea name="descripcion" maxlength="1000" placeholder="Describe qué incluye este servicio"></textarea>
    <div class="form-grid"><div><label>Duración (minutos)</label><input type="number" name="duracion" min="5" max="480" required></div>
    <div><label>Precio (MXN)</label><input type="number" name="precio" min="0" step="0.01" required></div></div>
    <label>Fotografías (hasta 3, máximo 5 MB cada una)</label><input type="file" name="fotos" accept="image/jpeg,image/png,image/webp" multiple>
    <button type="submit">Agregar servicio</button></form></div>
    <div class="card"><h2>Servicios registrados</h2>
    {% for s in servicios %}<article class="servicio-publico">
    {% set fotos=s.imagenes|from_json %}{% if fotos %}<div class="servicio-fotos">{% for foto in fotos %}<img src="{{url_for('servicio_foto',filename=foto)}}" alt="{{s.nombre}}">{% endfor %}</div>{% endif %}
    <h3>{{s.nombre}}</h3>{% if s.descripcion %}<p>{{s.descripcion}}</p>{% endif %}
    <small>{{s.duracion}} minutos · ${{"%.2f"|format(s.precio)}} MXN</small><p><a href="/servicio/{{s.id}}/editar">Editar servicio</a></p>
    <form method="POST" action="/servicio/{{s.id}}/eliminar"><input type="hidden" name="_csrf_token" value="{{csrf_token()}}"><button style="background:#9f2525">Eliminar servicio</button></form>
    </article>{% else %}<p>No hay servicios registrados.</p>{% endfor %}</div><a href="/dashboard">Volver al panel</a></main></body></html>
    """, estilo=ESTILO, servicios=servicios, mensaje=mensaje)


@app.route("/media/servicios/<filename>")
def servicio_foto(filename):
    if not re.fullmatch(r"[a-f0-9]{32}\.(?:jpg|png|webp)", filename):
        return "Archivo no encontrado", 404
    ruta = UPLOAD_DIR / filename
    if not ruta.is_file():
        return "Archivo no encontrado", 404
    mime = {".jpg":"image/jpeg", ".png":"image/png", ".webp":"image/webp"}[ruta.suffix]
    return send_file(ruta, mimetype=mime, conditional=True, max_age=86400)

@app.route("/servicio/<int:sid>/editar", methods=["GET","POST"])
@requiere_login
def editar_servicio(sid):
    con = db()
    servicio = con.execute("SELECT * FROM servicios WHERE id=? AND business_id=?",
                           (sid, session["business_id"])).fetchone()
    if not servicio:
        con.close()
        return "Servicio no encontrado", 404

    mensaje = ""
    if request.method == "POST":
        nuevas = []
        try:
            nombre = request.form.get("nombre", "").strip()
            descripcion = request.form.get("descripcion", "").strip()
            duracion = int(request.form.get("duracion", "0"))
            precio = float(request.form.get("precio", "-1"))
            if not nombre or not 5 <= duracion <= 480 or precio < 0:
                raise ValueError("Revisa nombre, duración y precio.")

            originales = filtro_json_seguro(servicio["imagenes"])
            solicitadas = set(request.form.getlist("quitar_foto"))
            # Solo se permite borrar archivos que ya pertenecen a este servicio.
            borrar = {f for f in originales if f in solicitadas}
            actuales = [f for f in originales if f not in borrar]

            archivos_nuevos = [a for a in request.files.getlist("fotos") if a and a.filename]
            if len(actuales) + len(archivos_nuevos) > 3:
                raise ValueError("El servicio puede tener máximo 3 fotografías en total.")
            nuevas = guardar_fotos_servicio(archivos_nuevos)

            imagenes = actuales + nuevas
            con.execute("""UPDATE servicios SET nombre=?,duracion=?,precio=?,descripcion=?,imagenes=?
                          WHERE id=? AND business_id=?""",
                        (nombre[:100], duracion, precio, descripcion[:1000],
                         json.dumps(imagenes), sid, session["business_id"]))
            con.commit()
            nuevas = []  # Ya están asociadas al servicio.
            try:
                eliminar_fotos_servicio(borrar)
            except OSError:
                # La actualización ya quedó confirmada; no invalidar las fotos nuevas.
                app.logger.exception("No se pudieron limpiar fotos antiguas del servicio %s", sid)
            con.close()
            return redirect("/servicios")
        except (ValueError, TypeError) as e:
            con.rollback()
            eliminar_fotos_servicio(nuevas)
            mensaje = str(e) or "Revisa los datos ingresados."
        except Exception:
            con.rollback()
            eliminar_fotos_servicio(nuevas)
            app.logger.exception("Error al actualizar el servicio %s", sid)
            mensaje = "No se pudieron guardar los cambios. Inténtalo de nuevo."

    servicio = con.execute("SELECT * FROM servicios WHERE id=? AND business_id=?",
                           (sid, session["business_id"])).fetchone()
    con.close()
    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Editar servicio | CITA PRO</title>{{estilo|safe}}</head><body><header><h1>Editar servicio</h1><p>Actualiza la información que verán tus clientes</p></header>
    <main><div class="card"><p role="status">{{mensaje}}</p><form method="POST" enctype="multipart/form-data">
    <input type="hidden" name="_csrf_token" value="{{csrf_token()}}">
    <label>Nombre del servicio</label><input name="nombre" value="{{s.nombre}}" required maxlength="100">
    <label>Descripción</label><textarea name="descripcion" maxlength="1000">{{s.descripcion or ''}}</textarea>
    <div class="form-grid"><div><label>Duración (minutos)</label><input type="number" name="duracion" min="5" max="480" value="{{s.duracion}}" required></div>
    <div><label>Precio (MXN)</label><input type="number" name="precio" min="0" step="0.01" value="{{s.precio}}" required></div></div>
    {% set fotos=s.imagenes|from_json %}{% if fotos %}<h3>Fotografías actuales</h3><div class="servicio-fotos">{% for foto in fotos %}<label><img src="{{url_for('servicio_foto',filename=foto)}}" alt="Foto del servicio"><span><input type="checkbox" name="quitar_foto" value="{{foto}}"> Quitar</span></label>{% endfor %}</div>{% endif %}
    <label>Agregar fotografías (máximo 3 en total, 5 MB cada una)</label><input type="file" name="fotos" accept="image/jpeg,image/png,image/webp" multiple>
    <button type="submit">Guardar cambios</button></form><a href="/servicios">Volver a servicios</a></div></main></body></html>
    """, estilo=ESTILO, s=servicio, mensaje=mensaje)

@app.route("/servicio/<int:sid>/eliminar", methods=["POST"])
@requiere_login
def eliminar_servicio(sid):
    con = db()
    usadas = con.execute("""
        SELECT COUNT(*) FROM citas
        WHERE servicio_id=? AND business_id=?
    """, (sid,session["business_id"])).fetchone()[0]

    if usadas:
        con.close()
        return "No se puede eliminar: tiene citas registradas. Puedes editarlo.",409

    fila = con.execute("SELECT imagenes FROM servicios WHERE id=? AND business_id=?",
                       (sid, session["business_id"])).fetchone()
    con.execute("""
        DELETE FROM servicios WHERE id=? AND business_id=?
    """, (sid,session["business_id"]))
    con.commit()
    con.close()
    if fila:
        eliminar_fotos_servicio(filtro_json_seguro(fila["imagenes"]))
    return redirect("/servicios")

@app.route("/cancelar/<int:cid>", methods=["POST"])
@requiere_login
def cancelar(cid):
    con = db()
    con.execute("""
        UPDATE citas SET estado='Cancelada'
        WHERE id=? AND business_id=? AND estado='Confirmada'
    """, (cid,session["business_id"]))
    con.commit()
    con.close()
    return redirect("/admin")

def slugificar(texto):
    texto = unicodedata.normalize("NFKD", texto).encode("ascii","ignore").decode()
    texto = re.sub(r"[^a-zA-Z0-9]+","-",texto.lower()).strip("-")
    return texto or "negocio"

@app.route("/negocios", methods=["GET","POST"])
@requiere_superadmin
def negocios():
    con = db()
    mensaje = ""

    if request.method == "POST":
        nombre = request.form.get("nombre","").strip()
        telefono = request.form.get("telefono","").strip()
        apertura = request.form.get("apertura","09:00")
        cierre = request.form.get("cierre","20:00")
        usuario = request.form.get("usuario","").strip()
        password = request.form.get("password","")
        dias = request.form.getlist("dias_laborales")

        try:
            desde = datetime.strptime(apertura,"%H:%M")
            hasta = datetime.strptime(cierre,"%H:%M")
            validos = {"0","1","2","3","4","5","6"}
            if not nombre or desde >= hasta:
                raise ValueError("Revisa el nombre y el horario.")
            if not usuario or len(password) < 8:
                raise ValueError("El usuario es obligatorio y la contraseña debe tener 8 caracteres.")
            if not dias or any(d not in validos for d in dias):
                raise ValueError("Selecciona los días de atención.")

            dias = ",".join(sorted(set(dias),key=int))
            base = slugificar(nombre)
            slug = base
            n = 2
            while con.execute("SELECT 1 FROM negocios WHERE slug=?",(slug,)).fetchone():
                slug = base + "-" + str(n)
                n += 1

            from werkzeug.security import generate_password_hash
            con.execute("BEGIN IMMEDIATE")
            cur = con.execute("""
                INSERT INTO negocios(nombre,telefono,apertura,cierre,dias_laborales,slug)
                VALUES(?,?,?,?,?,?)
            """, (nombre[:100],telefono[:20],apertura,cierre,dias,slug))
            nuevo_id = cur.lastrowid
            con.execute("""
                INSERT INTO administradores(usuario,password_hash,business_id,is_superadmin)
                VALUES(?,?,?,0)
            """, (usuario,generate_password_hash(password),nuevo_id))

            fecha_pendiente = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            con.execute("""
                INSERT INTO suscripciones
                (business_id,plan,estado,fecha_inicio,fecha_fin)
                VALUES(?, 'mensual', 'pendiente', ?, ?)
            """, (nuevo_id, fecha_pendiente, fecha_pendiente))

            con.commit()
            mensaje = "Negocio creado. Su página pública es: /b/" + slug

        except ValueError as e:
            con.rollback()
            mensaje = str(e)
        except sqlite3.IntegrityError:
            con.rollback()
            mensaje = "Ese nombre de usuario ya existe. Elige otro."

    lista = con.execute("""
        SELECT id,nombre,slug FROM negocios ORDER BY id
    """).fetchall()
    con.close()

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}</head><body><header><h1>Administrar negocios</h1></header>
    <main><div class="card"><h2>Registrar un negocio</h2><p>{{mensaje}}</p>
    <form method="POST"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}">
    <label>Nombre del negocio</label><input name="nombre" required>
    <label>WhatsApp</label><input name="telefono">
    <label>Usuario del propietario</label><input name="usuario" required>
    <label>Contraseña inicial (mínimo 8 caracteres)</label><input type="password" name="password" minlength="8" required>
    <label>Apertura</label><input type="time" name="apertura" value="09:00" required>
    <label>Cierre</label><input type="time" name="cierre" value="20:00" required>
    <h3>Días de atención</h3>
    {% for numero,dia in dias %}
    <div class="dia"><label><input type="checkbox" name="dias_laborales" value="{{numero}}" checked>{{dia}}</label></div>
    {% endfor %}
    <button>Crear negocio</button>
    </form></div>
    <div class="card"><h2>Negocios registrados</h2>
    {% for n in lista %}
    <p><b>{{n.nombre}}</b><br>Enlace: <a href="/b/{{n.slug}}">/b/{{n.slug}}</a></p>
    {% endfor %}
    </div><a href="/dashboard">Volver al panel</a></main></body></html>
    """, estilo=ESTILO, mensaje=mensaje, lista=lista, dias=DIAS)


@app.route("/suscripciones", methods=["GET", "POST"])
@requiere_superadmin
def panel_suscripciones():
    con = db()
    mensaje = ""

    try:
        ahora = datetime.now()
        inicio = ahora.strftime("%Y-%m-%d %H:%M:%S")

        # Registrar negocios antiguos sin suscripción como pendientes.
        negocios_sin_plan = con.execute("""
            SELECT id FROM negocios
            WHERE id NOT IN (
                SELECT business_id FROM suscripciones
            )
        """).fetchall()

        for negocio in negocios_sin_plan:
            con.execute("""
                INSERT OR IGNORE INTO suscripciones
                (business_id,plan,estado,fecha_inicio,fecha_fin)
                VALUES(?, 'mensual', 'pendiente', ?, ?)
            """, (negocio["id"], inicio, inicio))

        # Marcar vencimientos sin alterar negocios suspendidos.
        con.execute("""
            UPDATE suscripciones
            SET estado='vencida'
            WHERE estado='activa'
            AND datetime(fecha_fin) <= datetime('now','localtime')
        """)

        if request.method == "POST":
            negocio_id = request.form.get("business_id", type=int)
            accion = request.form.get("accion", "")

            negocio = con.execute(
                "SELECT id FROM negocios WHERE id=?",
                (negocio_id,)
            ).fetchone()

            if not negocio:
                mensaje = "Negocio no encontrado."
            elif accion == "suspender":
                con.execute("""
                    UPDATE suscripciones SET estado='suspendida'
                    WHERE business_id=?
                """, (negocio_id,))
                con.execute("""
                    INSERT INTO historial_suscripciones
                    (business_id,evento,plan,detalle,fecha)
                    SELECT business_id,'suspension',plan,
                           'Suspensión manual por administrador',?
                    FROM suscripciones WHERE business_id=?
                """, (inicio, negocio_id))
                mensaje = "Negocio suspendido."
            elif accion in ("renovar", "reactivar"):
                plan_solicitado = request.form.get("plan", "mensual")
                if plan_solicitado not in ("mensual", "anual"):
                    mensaje = "Selecciona un plan válido."
                else:
                    dias_plan = 365 if plan_solicitado == "anual" else 30
                    fin = ahora + timedelta(days=dias_plan)
                    con.execute("""
                        UPDATE suscripciones
                        SET plan=?,
                            estado='activa',
                            fecha_inicio=?,
                            fecha_fin=?
                        WHERE business_id=?
                    """, (
                        plan_solicitado,
                        inicio,
                        fin.strftime("%Y-%m-%d %H:%M:%S"),
                        negocio_id
                    ))
                    con.execute("""
                        INSERT INTO historial_suscripciones
                        (business_id,evento,plan,detalle,fecha)
                        VALUES(?,?,?,?,?)
                    """, (
                        negocio_id, "renovacion", plan_solicitado,
                        "Activación manual por administrador; pago no verificado",
                        inicio
                    ))
                    mensaje = "Plan " + plan_solicitado + " activado por " + str(dias_plan) + " días. Recuerda verificar el pago."
            else:
                mensaje = "Acción no válida."

        con.commit()

        lista = con.execute("""
            SELECT n.id,n.nombre,n.slug,
                   s.plan,s.estado,s.fecha_inicio,s.fecha_fin
            FROM negocios n
            LEFT JOIN suscripciones s ON s.business_id=n.id
            ORDER BY n.id
        """).fetchall()

        return render_template_string("""
        <!DOCTYPE html>
        <html lang="es">
        <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        {{estilo|safe}}
        </head>
        <body>
        <header>
            <h1>CITA PRO</h1>
            <p>Centro de control de suscripciones</p>
        </header>
        <main>
            <div class="card">
                <h2>Administración de planes</h2>
                <p>{{mensaje}}</p>
                <p>Negocios registrados: <b>{{lista|length}}</b></p>
            </div>

            {% for n in lista %}
            <div class="card">
                <h3>{{n.nombre}}</h3>
                <p>Plan: <b>{{n.plan or 'Sin plan'}}</b></p>
                <p>Estado: <b>{{n.estado or 'Sin estado'}}</b></p>
                <p>Inicio: {{n.fecha_inicio or '—'}}</p>
                <p>Vencimiento: {{n.fecha_fin or '—'}}</p>
                <p><a href="/b/{{n.slug}}">Ver página pública</a></p>

                <form method="POST"><input type="hidden" name="_csrf_token" value="{{ csrf_token() }}">
                    <input type="hidden" name="business_id"
                           value="{{n.id}}">
                    <label>Plan para renovar</label>
                    <select name="plan">
                        <option value="mensual">Mensual - 30 días</option>
                        <option value="anual">Anual - 365 días</option>
                    </select>
                    <button name="accion" value="renovar">
                        Renovar 30 días
                    </button>
                    <button name="accion" value="suspender"
                            style="background:#b91c1c">
                        Suspender negocio
                    </button>
                    <button name="accion" value="reactivar"
                            style="background:#15803d">
                        Reactivar por 30 días
                    </button>
                </form>
            </div>
            {% endfor %}
            <p><a href="/dashboard">Volver al panel</a></p>
        </main>
        </body>
        </html>
        """, estilo=ESTILO, lista=lista, mensaje=mensaje)

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# CITA PRO | MERCADO PAGO
# Requiere: requests, mercadopago_secrets.json y URL pública HTTPS
# No existe prueba de 7 días. El mes gratuito inicia solo al autorizar la suscripción.
# ============================================================
import json
import uuid
import requests

MP_API = "https://api.mercadopago.com"

def mp_config():
    """Lee el token desde Railway o desde el archivo local protegido."""
    token_env = os.environ.get("MP_ACCESS_TOKEN", "").strip()
    if token_env:
        return token_env

    ruta = os.environ.get("CITA_PRO_MP_CONFIG", "mercadopago_secrets.json")
    if not os.path.isfile(ruta):
        raise RuntimeError("Falta configurar MP_ACCESS_TOKEN")
    with open(ruta, "r", encoding="utf-8") as archivo:
        datos = json.load(archivo)
    token = str(datos.get("access_token", "")).strip()
    if not token:
        raise RuntimeError("Falta access_token en la configuración local")
    return token

def mp_base_url():
    base = os.environ.get("CITA_PRO_BASE_URL", "").strip().rstrip("/")
    if not base.startswith("https://"):
        raise RuntimeError(
            "Falta CITA_PRO_BASE_URL con una dirección HTTPS pública. "
            "No uses 127.0.0.1 ni localhost para recibir Webhooks."
        )
    return base

def mp_headers():
    return {
        "Authorization": "Bearer " + mp_config(),
        "Content-Type": "application/json"
    }

def preparar_tablas_mp():
    con = db()
    con.execute("""
        CREATE TABLE IF NOT EXISTS pagos_cita_pro(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            referencia TEXT NOT NULL UNIQUE,
            business_id INTEGER NOT NULL,
            tipo TEXT NOT NULL,
            monto REAL NOT NULL,
            moneda TEXT NOT NULL DEFAULT 'MXN',
            estado TEXT NOT NULL DEFAULT 'pendiente',
            mp_payment_id TEXT UNIQUE,
            mp_preference_id TEXT,
            mp_preapproval_id TEXT,
            email_pagador TEXT,
            creado TEXT NOT NULL,
            actualizado TEXT NOT NULL
        )
    """)
    con.execute("""
        CREATE INDEX IF NOT EXISTS idx_pagos_cita_pro_negocio
        ON pagos_cita_pro(business_id, creado)
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS cita_pro_mp_plan(
            id INTEGER PRIMARY KEY CHECK(id=1),
            mp_plan_id TEXT NOT NULL,
            init_point TEXT NOT NULL,
            creado TEXT NOT NULL
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS cita_pro_mp_eventos(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mp_event_id TEXT NOT NULL UNIQUE,
            business_id INTEGER NOT NULL,
            tipo TEXT NOT NULL,
            estado TEXT NOT NULL,
            creado TEXT NOT NULL
        )
    """)
    con.commit()
    con.close()

def mp_obtener_pago(payment_id):
    r = requests.get(
        MP_API + "/v1/payments/" + str(payment_id),
        headers=mp_headers(), timeout=25
    )
    r.raise_for_status()
    return r.json()

def mp_obtener_preapproval(preapproval_id):
    r = requests.get(
        MP_API + "/preapproval/" + str(preapproval_id),
        headers=mp_headers(), timeout=25
    )
    r.raise_for_status()
    return r.json()

def mp_obtener_o_crear_plan():
    """
    Crea una sola plantilla mensual: $100 MXN y un mes gratuito.
    Mercado Pago aloja el checkout y la autorización de la tarjeta.
    """
    con = db()
    plan = con.execute(
        "SELECT mp_plan_id,init_point FROM cita_pro_mp_plan WHERE id=1"
    ).fetchone()
    con.close()
    if plan:
        try:
            verificado = requests.get(
                MP_API + "/preapproval_plan/" + str(plan["mp_plan_id"]),
                headers=mp_headers(), timeout=25
            )
            verificado.raise_for_status()
            remoto = verificado.json()
            recurring = remoto.get("auto_recurring") or {}
            trial = recurring.get("free_trial") or {}
            correcto = (
                round(float(recurring.get("transaction_amount", 0)), 2) == 100.00
                and recurring.get("currency_id") == "MXN"
                and int(recurring.get("frequency", 0)) == 1
                and recurring.get("frequency_type") == "months"
                and int(trial.get("frequency", 0)) == 1
                and trial.get("frequency_type") == "months"
                and remoto.get("status") not in ("cancelled", "canceled")
            )
            if correcto:
                return {"id": plan["mp_plan_id"], "init_point": plan["init_point"]}
        except Exception:
            app.logger.warning("No se pudo validar el plan guardado; se creará uno nuevo.")

    base = mp_base_url()
    payload = {
        "reason": "CITA PRO - Mensualidad",
        "auto_recurring": {
            "frequency": 1,
            "frequency_type": "months",
            "transaction_amount": 100,
            "currency_id": "MXN",
            "free_trial": {
                "frequency": 1,
                "frequency_type": "months"
            }
        },
        "back_url": base + "/mp/suscripcion-retorno"
    }
    headers = mp_headers()
    headers["X-Idempotency-Key"] = "citapro-plan-mensual-100-v1"
    r = requests.post(
        MP_API + "/preapproval_plan",
        headers=headers, json=payload, timeout=25
    )
    r.raise_for_status()
    datos = r.json()
    if not datos.get("id") or not datos.get("init_point"):
        raise RuntimeError("Mercado Pago no devolvió el plan y su enlace de pago")
    con = db()
    con.execute("""
        INSERT OR REPLACE INTO cita_pro_mp_plan(id,mp_plan_id,init_point,creado)
        VALUES(1,?,?,?)
    """, (
        str(datos["id"]), datos["init_point"],
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ))
    con.commit()
    con.close()
    return datos


def mp_activar_mes_gratis(business_id, preapproval):
    """Activa un único mes gratis solo con inscripción pagada y preapproval vinculado."""
    if not isinstance(preapproval, dict) or preapproval.get("status") != "authorized":
        return False
    preapproval_id = str(preapproval.get("id") or "")
    referencia = str(preapproval.get("external_reference") or "")
    recurring = preapproval.get("auto_recurring") or {}
    try:
        monto_recurrente = float(recurring.get("transaction_amount", 0))
    except (TypeError, ValueError):
        return False
    if (not preapproval_id or not referencia.startswith("CITAPRO-INS-")
            or round(monto_recurrente, 2) != 100.00
            or recurring.get("currency_id") != "MXN"):
        return False
    try:
        referencia_business_id = int(referencia.split("-")[2])
    except (ValueError, IndexError):
        return False
    if referencia_business_id != int(business_id):
        return False

    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        orden = con.execute("""
            SELECT * FROM pagos_cita_pro
            WHERE referencia=? AND business_id=? AND tipo='inscripcion'
              AND estado IN ('aprobado','suscripcion_creando','suscripcion_activa')
        """, (referencia, business_id)).fetchone()
        if (not orden or not orden["mp_payment_id"]
                or round(float(orden["monto"]), 2) != 100.00
                or orden["moneda"] != "MXN"):
            con.rollback()
            return False
        if orden["mp_preapproval_id"] and str(orden["mp_preapproval_id"]) != preapproval_id:
            con.rollback()
            return False
        if orden["estado"] == "suscripcion_activa":
            con.commit()
            return True
        ahora = datetime.now()
        fin = ahora + timedelta(days=30)
        actualizada = con.execute("""
            UPDATE suscripciones
            SET plan='mensual', estado='activa', fecha_inicio=?, fecha_fin=?
            WHERE business_id=?
        """, (ahora.strftime("%Y-%m-%d %H:%M:%S"),
              fin.strftime("%Y-%m-%d %H:%M:%S"), business_id))
        if actualizada.rowcount != 1:
            con.rollback()
            return False
        pago_actualizado = con.execute("""
            UPDATE pagos_cita_pro
            SET estado='suscripcion_activa', mp_preapproval_id=?, actualizado=?
            WHERE id=? AND estado IN ('aprobado','suscripcion_creando')
              AND (mp_preapproval_id IS NULL OR mp_preapproval_id=?)
        """, (
            preapproval_id,
            ahora.strftime("%Y-%m-%d %H:%M:%S"),
            orden["id"],
            preapproval_id
        ))
        if pago_actualizado.rowcount != 1:
            con.rollback()
            return False
        con.execute("""
            INSERT INTO historial_suscripciones
            (business_id,evento,plan,detalle,fecha)
            VALUES(?,?,?,?,?)
        """, (business_id, "mes_gratis_mp", "mensual",
              "Mes gratuito iniciado tras autorización de suscripción Mercado Pago",
              ahora.strftime("%Y-%m-%d %H:%M:%S")))
        con.commit()
        return True
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def mp_procesar_pago(payment_id):
    """Verifica el pago consultándolo directamente en Mercado Pago."""
    pago = mp_obtener_pago(payment_id)
    referencia = str(pago.get("external_reference") or "")
    if not referencia.startswith("CITAPRO-INS-"):
        return False, "Referencia de pago no reconocida"

    if pago.get("status") != "approved":
        return False, "El pago todavía no está aprobado"

    try:
        monto = float(pago.get("transaction_amount", 0))
    except (TypeError, ValueError):
        return False, "Monto inválido"

    if round(monto, 2) != 100.00 or pago.get("currency_id") != "MXN":
        return False, "El monto o la moneda no coinciden"

    con = db()
    orden = con.execute("""
        SELECT * FROM pagos_cita_pro
        WHERE referencia=? AND tipo='inscripcion'
    """, (referencia,)).fetchone()

    if not orden:
        con.close()
        return False, "No existe una orden local para este pago"
    try:
        business_ref = int(referencia.split("-")[2])
    except (ValueError, IndexError):
        con.close()
        return False, "Referencia de negocio inválida"
    if business_ref != int(orden["business_id"]):
        con.close()
        return False, "El negocio no coincide con la referencia"
    if str(pago.get("external_reference_business_id") or orden["business_id"]) != str(orden["business_id"]):
        con.close()
        return False, "El negocio no coincide"
    usado = con.execute("""
        SELECT referencia FROM pagos_cita_pro
        WHERE mp_payment_id=? AND referencia<>?
    """, (str(pago.get("id")), referencia)).fetchone()
    if usado:
        con.close()
        return False, "El pago ya está vinculado a otra orden"

    con.execute("""
        UPDATE pagos_cita_pro
        SET estado=CASE WHEN estado IN ('suscripcion_activa','suscripcion_creando') THEN estado ELSE 'aprobado' END,
            mp_payment_id=?, email_pagador=?, actualizado=?
        WHERE referencia=?
    """, (
        str(pago.get("id")),
        str((pago.get("payer") or {}).get("email") or orden["email_pagador"] or "").strip().lower(),
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        referencia
    ))
    con.commit()
    con.close()
    return True, referencia

@app.route("/mp/iniciar-inscripcion", methods=["POST"])
def mp_iniciar_inscripcion():
    if "admin_id" not in session or session.get("is_superadmin"):
        return "Inicia sesión como propietario del negocio para continuar.", 403

    business_id = int(session["business_id"])
    try:
        base = mp_base_url()
        token_headers = mp_headers()
        email = request.form.get("email", "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            return "Escribe un correo válido para asociar la inscripción y la suscripción.", 400
        referencia = "CITAPRO-INS-" + str(business_id) + "-" + uuid.uuid4().hex[:14]
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        con = db()
        con.execute("""
            INSERT INTO pagos_cita_pro
            (referencia,business_id,tipo,monto,moneda,estado,email_pagador,creado,actualizado)
            VALUES(?,?,'inscripcion',100,'MXN','pendiente',?,?,?)
        """, (referencia, business_id, email, ahora, ahora))
        con.commit()
        con.close()

        payload = {
            "items": [{
                "title": "CITA PRO - Inscripción",
                "description": "Pago único de inscripción",
                "quantity": 1,
                "currency_id": "MXN",
                "unit_price": 100
            }],
            "external_reference": referencia,
            "payer": {"email": email},
            "notification_url": base + "/mp/webhook",
            "back_urls": {
                "success": base + "/mp/retorno",
                "pending": base + "/mp/retorno",
                "failure": base + "/mp/retorno"
            },
            "auto_return": "approved"
        }
        token_headers["X-Idempotency-Key"] = "citapro-inscripcion-" + referencia
        r = requests.post(
            MP_API + "/checkout/preferences",
            headers=token_headers, json=payload, timeout=25
        )
        r.raise_for_status()
        pref = r.json()

        con = db()
        con.execute("""
            UPDATE pagos_cita_pro SET mp_preference_id=?, actualizado=?
            WHERE referencia=?
        """, (str(pref.get("id")), ahora, referencia))
        con.commit()
        con.close()

        destino = pref.get("init_point")
        if not destino:
            raise RuntimeError("Mercado Pago no devolvió init_point")
        return redirect(destino)
    except Exception as e:
        app.logger.exception("Error creando checkout de inscripción")
        return "No se pudo crear el pago: " + str(e), 503


def mp_crear_suscripcion(referencia):
    """Crea una suscripción individual; reserva la orden para evitar duplicados concurrentes."""
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        orden = con.execute("""
            SELECT * FROM pagos_cita_pro
            WHERE referencia=? AND tipo='inscripcion'
              AND estado IN ('aprobado','suscripcion_creando','suscripcion_activa')
        """, (referencia,)).fetchone()
        if not orden:
            raise RuntimeError("No existe una inscripción aprobada para esta referencia")
        if orden["mp_preapproval_id"]:
            preapproval_id = str(orden["mp_preapproval_id"])
            con.commit()
            con.close()
            existente = mp_obtener_preapproval(preapproval_id)
            if existente.get("init_point"):
                return existente
            raise RuntimeError("La autorización existente no devolvió un enlace válido")
        if orden["estado"] == "suscripcion_creando":
            raise RuntimeError("La autorización ya se está creando. No se generará otra para evitar duplicados.")
        reserva = con.execute("""
            UPDATE pagos_cita_pro SET estado='suscripcion_creando', actualizado=?
            WHERE id=? AND estado='aprobado' AND mp_preapproval_id IS NULL
        """, (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), orden["id"]))
        if reserva.rowcount != 1:
            raise RuntimeError("No se pudo reservar la orden para crear la autorización")
        con.commit()
    except Exception:
        if con.in_transaction:
            con.rollback()
        con.close()
        raise
    con.close()

    solicitud_enviada = False

    try:
        plan = mp_obtener_o_crear_plan()
        base = mp_base_url()
        payload = {
            "preapproval_plan_id": str(plan["id"]),
            "external_reference": referencia,
            "payer_email": orden["email_pagador"],
            "back_url": base + "/mp/suscripcion-retorno"
        }
        headers = mp_headers()
        headers["X-Idempotency-Key"] = "citapro-preapproval-" + referencia
        solicitud_enviada = True
        r = requests.post(
            MP_API + "/preapproval", headers=headers,
            json=payload, timeout=25
        )
        r.raise_for_status()
        sub = r.json()
        if not sub.get("id") or not sub.get("init_point"):
            raise RuntimeError("Mercado Pago no devolvió la autorización individual")
        con = db()
        try:
            vinculacion = con.execute("""
                UPDATE pagos_cita_pro
                SET mp_preapproval_id=?, actualizado=?
                WHERE referencia=? AND estado='suscripcion_creando'
                  AND mp_preapproval_id IS NULL
            """, (str(sub["id"]), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), referencia))
            if vinculacion.rowcount != 1:
                con.rollback()
                raise RuntimeError("No se pudo guardar el identificador de la autorización")
            con.commit()
        finally:
            con.close()
        return sub
    except Exception:
        if not solicitud_enviada:
            con = db()
            try:
                con.execute("""
                    UPDATE pagos_cita_pro SET estado='aprobado', actualizado=?
                    WHERE referencia=? AND estado='suscripcion_creando'
                      AND mp_preapproval_id IS NULL
                """, (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), referencia))
                con.commit()
            finally:
                con.close()
        else:
            app.logger.exception(
                "Solicitud enviada o posiblemente enviada a Mercado Pago. "
                "Se conserva suscripcion_creando para evitar duplicados."
            )
        raise



@app.route("/mp/retorno")
def mp_retorno():
    payment_id = request.args.get("payment_id") or request.args.get("collection_id")
    if not payment_id:
        return "No se recibió el identificador del pago.", 400
    try:
        ok, resultado = mp_procesar_pago(payment_id)
        if not ok:
            return "Pago no confirmado: " + resultado, 402
        sub = mp_crear_suscripcion(resultado)
        return redirect(sub["init_point"])
    except Exception:
        app.logger.exception("Error creando autorización de suscripción")
        return "El pago se verificó, pero no se pudo iniciar la autorización mensual. Contacta al administrador.", 503


@app.route("/mp/suscripcion-retorno")
def mp_suscripcion_retorno():
    preapproval_id = request.args.get("preapproval_id")
    if not preapproval_id:
        return "No se recibió el identificador de suscripción.", 400
    try:
        sub = mp_obtener_preapproval(preapproval_id)
        if str(sub.get("id") or "") != str(preapproval_id):
            return "El identificador de autorización no coincide con Mercado Pago.", 409
        referencia = str(sub.get("external_reference") or "")
        if not referencia.startswith("CITAPRO-INS-"):
            return "La referencia de suscripción no es válida.", 400

        con = db()
        orden = con.execute("""
            SELECT * FROM pagos_cita_pro
            WHERE referencia=? AND tipo='inscripcion'
              AND estado IN ('aprobado','suscripcion_creando','suscripcion_activa')
        """, (referencia,)).fetchone()
        if not orden:
            con.close()
            return "No se encontró la inscripción pagada asociada.", 404

        vinculacion = con.execute("""
            UPDATE pagos_cita_pro SET mp_preapproval_id=?, actualizado=?
            WHERE referencia=? AND tipo='inscripcion'
              AND estado IN ('aprobado','suscripcion_creando','suscripcion_activa')
              AND (mp_preapproval_id IS NULL OR mp_preapproval_id=?)
        """, (
            str(preapproval_id),
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            referencia, str(preapproval_id)
        ))
        if vinculacion.rowcount != 1:
            con.close()
            return "Esta inscripción ya está vinculada a otra autorización.", 409
        con.commit()
        con.close()

        if mp_activar_mes_gratis(int(orden["business_id"]), sub):
            return ("¡Suscripción autorizada! Tu primer mes está gratis. "
                    "Después se cobrarán automáticamente $100 MXN al mes."), 200
        return ("La autorización aún no está confirmada. No se activó el mes gratis."), 202
    except Exception:
        app.logger.exception("Error verificando autorización de suscripción")
        return "No fue posible verificar la suscripción.", 503

@app.route("/mp/webhook", methods=["POST"])
def mp_webhook():
    """
    El Webhook solo dispara una consulta autenticada a la API.
    No se confía en el importe/estado enviado en el cuerpo.
    Configura MP_WEBHOOK_SECRET para validar firma antes de producción.
    """
    secret = os.environ.get("MP_WEBHOOK_SECRET", "").strip()
    if not secret:
        app.logger.error("Webhook rechazado: falta MP_WEBHOOK_SECRET")
        return "Webhook no configurado", 503
    # Validación HMAC SHA-256 obligatoria según la documentación oficial de Mercado Pago.
    firma = request.headers.get("x-signature", "")
    request_id = request.headers.get("x-request-id", "")
    data_id_firma = request.args.get("data.id") or ""
    campos = {}
    for parte in firma.split(","):
        if "=" in parte:
            k, v = parte.strip().split("=", 1)
            campos[k] = v
    ts, v1 = campos.get("ts"), campos.get("v1")
    if not (ts and v1 and request_id and data_id_firma):
        return "Firma incompleta", 401
    manifiesto = f"id:{data_id_firma};request-id:{request_id};ts:{ts};"
    esperado = hmac.new(secret.encode(), manifiesto.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(esperado, v1):
        return "Firma inválida", 401

    datos = request.get_json(silent=True) or {}
    tipo = datos.get("type") or request.args.get("type")
    data_id = (datos.get("data") or {}).get("id") or request.args.get("data.id")
    if str(data_id or "") != str(data_id_firma):
        return "Identificador de evento no coincide con la firma", 401
    try:
        if tipo == "payment" and data_id:
            mp_procesar_pago(data_id)
        elif tipo in ("subscription_preapproval", "preapproval") and data_id:
            sub = mp_obtener_preapproval(data_id)
            if str(sub.get("id") or "") != str(data_id):
                return "El identificador de autorización no coincide con Mercado Pago", 409
            referencia = str(sub.get("external_reference") or "")
            con = db()
            orden = con.execute("""
                SELECT * FROM pagos_cita_pro
                WHERE referencia=? AND tipo='inscripcion'
                  AND estado IN ('aprobado','suscripcion_creando','suscripcion_activa')
            """, (referencia,)).fetchone()
            if orden:
                business_id = int(orden["business_id"])
                vinculacion = con.execute("""
                    UPDATE pagos_cita_pro SET mp_preapproval_id=?, actualizado=?
                    WHERE id=?
                      AND (mp_preapproval_id IS NULL OR mp_preapproval_id=?)
                """, (
                    str(data_id), datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    orden["id"], str(data_id)
                ))
                if vinculacion.rowcount != 1:
                    con.close()
                    return "La inscripción ya está vinculada a otra autorización", 409
                con.commit()
                con.close()
                if sub.get("status") == "authorized":
                    mp_activar_mes_gratis(business_id, sub)
                elif sub.get("status") in ("cancelled", "canceled", "paused"):
                    con = db()
                    con.execute("""
                        UPDATE suscripciones SET estado='suspendida'
                        WHERE business_id=?
                    """, (business_id,))
                    con.commit()
                    con.close()
            else:
                con.close()
        elif tipo == "subscription_authorized_payment" and data_id:
            r = requests.get(
                MP_API + "/authorized_payments/" + str(data_id),
                headers=mp_headers(), timeout=25
            )
            r.raise_for_status()
            factura = r.json()
            preapproval_id = str(factura.get("preapproval_id") or "")
            pago_factura = factura.get("payment") or {}

            try:
                monto_recurrente = float(factura.get("transaction_amount", 0))
            except (TypeError, ValueError):
                monto_recurrente = 0

            if (
                str(pago_factura.get("status")) == "approved"
                and round(monto_recurrente, 2) == 100.00
                and factura.get("currency_id") == "MXN"
                and preapproval_id
            ):
                con = db()
                try:
                    con.execute("BEGIN IMMEDIATE")

                    orden = con.execute("""
                        SELECT business_id FROM pagos_cita_pro
                        WHERE mp_preapproval_id=? LIMIT 1
                    """, (preapproval_id,)).fetchone()

                    if not orden:
                        con.rollback()
                    else:
                        evento_id = str(data_id)
                        ya = con.execute("""
                            SELECT 1 FROM cita_pro_mp_eventos
                            WHERE mp_event_id=?
                        """, (evento_id,)).fetchone()

                        if ya:
                            con.commit()
                        else:
                            business_id = int(orden["business_id"])
                            ahora = datetime.now()

                            fila = con.execute("""
                                SELECT fecha_fin FROM suscripciones
                                WHERE business_id=?
                            """, (business_id,)).fetchone()

                            if not fila or not fila["fecha_fin"]:
                                raise RuntimeError(
                                    "No existe una suscripción vigente para "
                                    "el negocio del cobro mensual."
                                )

                            try:
                                fecha_fin = datetime.fromisoformat(
                                    fila["fecha_fin"]
                                )
                            except (TypeError, ValueError):
                                fecha_fin = ahora

                            inicio_extension = (
                                fecha_fin if fecha_fin > ahora else ahora
                            )
                            nuevo_fin = inicio_extension + timedelta(days=30)

                            actualizacion = con.execute("""
                                UPDATE suscripciones
                                SET plan='mensual', estado='activa',
                                    fecha_fin=?
                                WHERE business_id=?
                            """, (
                                nuevo_fin.strftime("%Y-%m-%d %H:%M:%S"),
                                business_id
                            ))

                            if actualizacion.rowcount != 1:
                                raise RuntimeError(
                                    "No se pudo actualizar la suscripción "
                                    "del cobro mensual."
                                )

                            con.execute("""
                                INSERT INTO cita_pro_mp_eventos
                                (mp_event_id,business_id,tipo,estado,creado)
                                VALUES(?,?,?,'aprobado',?)
                            """, (
                                evento_id, business_id, "mensualidad",
                                ahora.strftime("%Y-%m-%d %H:%M:%S")
                            ))

                            con.execute("""
                                INSERT INTO historial_suscripciones
                                (business_id,evento,plan,detalle,fecha)
                                VALUES(?,?,?,?,?)
                            """, (
                                business_id, "mensualidad_mp", "mensual",
                                "Mensualidad de $100 MXN confirmada por Mercado Pago",
                                ahora.strftime("%Y-%m-%d %H:%M:%S")
                            ))

                            con.commit()

                except Exception:
                    con.rollback()
                    raise
                finally:
                    con.close()
        return jsonify({"recibido": True}), 200
    except Exception:
        app.logger.exception("Error procesando Webhook Mercado Pago")
        return jsonify({"recibido": False}), 500

# Añade dependencias de firma usadas por Webhooks.
import hmac
import hashlib

# Inicializa el esquema tanto con Gunicorn como al ejecutar localmente.
try:
    preparar()
    preparar_tablas_mp()
except Exception:
    app.logger.exception("No se pudo preparar la base de datos")
    raise


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "5001")),
        debug=False
    )

# ============================================================
