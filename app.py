from flask import Flask, request, redirect, render_template_string, flash, session, jsonify, url_for
import sqlite3
import os
import secrets
import re
import unicodedata
from functools import wraps
from datetime import datetime, timedelta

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
    SESSION_COOKIE_SECURE=os.environ.get("CITA_PRO_BASE_URL", "").startswith("https://")
)

DB = os.environ.get("CITA_PRO_DB_PATH", "citas.db")

ESTILO = """
<style>
*{box-sizing:border-box}
body{margin:0;background:#101827;color:#f1f5f9;font-family:Arial,sans-serif}
header{background:#17243a;padding:22px}
header h1{color:#38bdf8;margin:0}
main{max-width:850px;margin:auto;padding:18px}
.card{background:#1e293b;padding:19px;border-radius:14px;margin-bottom:16px}
input,select,button{width:100%;padding:13px;margin:8px 0;border:0;border-radius:8px}
input,select{background:#334155;color:white}
button{background:#0284c7;color:white;font-weight:bold;cursor:pointer}
a{color:#38bdf8}
small,.muted{color:#94a3b8}
.cita{border-bottom:1px solid #475569;padding:12px 0}
.dia{display:flex;align-items:center;gap:10px;margin:8px 0}
.dia input{width:auto;margin:0}
.dia label{display:flex;align-items:center;gap:10px}
h2,h3{color:#e2e8f0}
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
            plan TEXT NOT NULL DEFAULT 'prueba',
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
        SELECT id,nombre,duracion,precio FROM servicios
        WHERE business_id=? ORDER BY id
    """, (negocio["id"],)).fetchall()
    con.close()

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
      <form method="POST" action="{{accion}}">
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
    servicio.addEventListener("change", cargarHorarios);
    fecha.addEventListener("change", cargarHorarios);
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
    <h2>Tu periodo de prueba terminó o tu suscripción no está activa</h2>
    <p>Inscripción: <b>$50 MXN</b> pago único.</p>
    <p>Después de confirmar la inscripción, podrás autorizar un mes gratis.
    Al terminar, se cobrarán automáticamente <b>$100 MXN al mes</b>
    a la tarjeta autorizada. Puedes cancelar la suscripción desde Mercado Pago.</p>
    {% if puede_pagar %}
    <form method="POST" action="/mp/iniciar-inscripcion">
      <label>Correo electrónico para tu suscripción</label>
      <input type="email" name="email" required placeholder="tucorreo@ejemplo.com">
      <p>Usa el mismo correo cuando Mercado Pago te pida autorizar la mensualidad.</p>
      <button>Continuar al pago de inscripción ($50)</button>
    </form>
    {% else %}
    <p><a href="/login">Inicia sesión como propietario</a> para continuar.</p>
    {% endif %}
    </div></main></body></html>
    """, estilo=ESTILO, puede_pagar=puede_pagar)



@app.route("/registro", methods=["GET", "POST"])
def registro_publico():
    mensaje = ""
    con = None

    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        telefono = request.form.get("telefono", "").strip()
        usuario = request.form.get("usuario", "").strip()
        password = request.form.get("password", "")
        email = request.form.get("email", "").strip().lower()
        apertura = request.form.get("apertura", "09:00")
        cierre = request.form.get("cierre", "20:00")
        dias = request.form.getlist("dias_laborales")

        try:
            desde = datetime.strptime(apertura, "%H:%M")
            hasta = datetime.strptime(cierre, "%H:%M")
            validos = {"0", "1", "2", "3", "4", "5", "6"}

            if not nombre or not telefono or not usuario:
                raise ValueError("Completa todos los datos del negocio.")
            if len(password) < 8:
                raise ValueError("La contraseña debe tener al menos 8 caracteres.")
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                raise ValueError("Escribe un correo electrónico válido.")
            if desde >= hasta:
                raise ValueError("Revisa el horario de apertura y cierre.")
            if not dias or any(d not in validos for d in dias):
                raise ValueError("Selecciona los días de atención.")

            dias = ",".join(sorted(set(dias), key=int))
            con = db()
            con.execute("BEGIN IMMEDIATE")

            if con.execute(
                "SELECT 1 FROM administradores WHERE usuario=?", (usuario,)
            ).fetchone():
                raise ValueError("Ese nombre de usuario ya está registrado.")

            base = slugificar(nombre)
            slug = base
            numero = 2
            while con.execute(
                "SELECT 1 FROM negocios WHERE slug=?", (slug,)
            ).fetchone():
                slug = base + "-" + str(numero)
                numero += 1

            from werkzeug.security import generate_password_hash

            cur = con.execute("""
                INSERT INTO negocios
                (nombre, telefono, apertura, cierre, dias_laborales, slug)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (nombre[:100], telefono[:20], apertura, cierre, dias, slug))

            nuevo_id = cur.lastrowid
            cur_admin = con.execute("""
                INSERT INTO administradores
                (usuario, password_hash, business_id, is_superadmin)
                VALUES (?, ?, ?, 0)
            """, (usuario, generate_password_hash(password), nuevo_id))

            ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            con.execute("""
                INSERT INTO suscripciones
                (business_id, plan, estado, fecha_inicio, fecha_fin)
                VALUES (?, 'mensual', 'pendiente', ?, ?)
            """, (nuevo_id, ahora, ahora))

            con.commit()
            admin_id = cur_admin.lastrowid
            con.close()
            con = None

            session.clear()
            session["admin_id"] = admin_id
            session["business_id"] = nuevo_id
            session["is_superadmin"] = False

            return render_template_string("""
            <!DOCTYPE html>
            <html lang="es">
            <head>
              <meta charset="UTF-8">
              <meta name="viewport" content="width=device-width,initial-scale=1">
              {{ estilo|safe }}
            </head>
            <body>
              <header><h1>CITA PRO</h1></header>
              <main><div class="card">
                <h2>¡Negocio registrado!</h2>
                <p>Tu cuenta se creó correctamente.</p>
                <p>Inscripción: <b>$50 MXN</b>, pago único.</p>
                <p>Después de pagar y autorizar la suscripción tendrás
                <b>un mes gratis</b>. Al terminar, se cobrarán
                automáticamente <b>$100 MXN mensuales</b>.</p>
                <form method="POST" action="/mp/iniciar-inscripcion">
                  <input type="hidden" name="email" value="{{ email }}">
                  <button>Continuar al pago de inscripción ($50)</button>
                </form>
              </div></main>
            </body>
            </html>
            """, estilo=ESTILO, email=email)

        except ValueError as e:
            if con is not None:
                if con.in_transaction:
                    con.rollback()
                con.close()
                con = None
            mensaje = str(e)
        except sqlite3.IntegrityError:
            if con is not None:
                if con.in_transaction:
                    con.rollback()
                con.close()
                con = None
            mensaje = "El usuario o los datos del negocio ya están registrados."
        except Exception:
            if con is not None:
                if con.in_transaction:
                    con.rollback()
                con.close()
            raise

    return render_template_string("""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      {{ estilo|safe }}
    </head>
    <body>
      <header><h1>CITA PRO</h1></header>
      <main><div class="card">
        <h2>Registrar mi negocio</h2>
        <p>{{ mensaje }}</p>
        <form method="POST">
          <label>Nombre del negocio</label>
          <input name="nombre" required maxlength="100">

          <label>WhatsApp del negocio</label>
          <input name="telefono" required maxlength="20">

          <label>Correo electrónico</label>
          <input type="email" name="email" required>

          <label>Nombre de usuario para ingresar</label>
          <input name="usuario" required autocomplete="username">

          <label>Contraseña (mínimo 8 caracteres)</label>
          <input type="password" name="password" required minlength="8"
                 autocomplete="new-password">

          <label>Hora de apertura</label>
          <input type="time" name="apertura" value="09:00" required>

          <label>Hora de cierre</label>
          <input type="time" name="cierre" value="20:00" required>

          <label>Días de atención</label>
          {% for numero, dia in dias %}
            <label style="display:block">
              <input type="checkbox" name="dias_laborales" value="{{ numero }}"
                     style="width:auto">
              {{ dia }}
            </label>
          {% endfor %}

          <button type="submit">Guardar negocio y continuar</button>
        </form>
        <p><a href="/login">Ya tengo una cuenta</a></p>
      </div></main>
    </body>
    </html>
    """, estilo=ESTILO, mensaje=mensaje,
    dias=[
        ("0", "Lunes"), ("1", "Martes"), ("2", "Miércoles"),
        ("3", "Jueves"), ("4", "Viernes"), ("5", "Sábado"),
        ("6", "Domingo")
    ])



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
    <form method="POST">
    <label>Usuario</label><input name="usuario" required autocomplete="username">
    <label>Contraseña</label><input type="password" name="password" required autocomplete="current-password">
    <button>Iniciar sesión</button>
    </form>
    <p><a href="/registro"><button type="button">Registrarme</button></a></p>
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

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}</head><body>
    <header><h1>{{negocio.nombre}}</h1><p>Panel de control CITA PRO</p></header>
    <main>
    <div class="card"><h2>Resumen</h2>
    <p>Total de citas: <b>{{total}}</b></p>
    <p>Confirmadas: <b>{{confirmadas}}</b></p>
    <p>Canceladas: <b>{{canceladas}}</b></p>
    <h2>Ingresos potenciales</h2>
    <h1>${{"%.2f"|format(ingresos)}}</h1>
    </div>
    <div class="card"><h2>Administrar negocio</h2>
    <p><a href="/admin">Ver reservaciones</a></p>
    <p><a href="/servicios">Administrar servicios</a></p>
    <p><a href="/configuracion">Configuración y días de trabajo</a></p>
    <p><a href="{{publico}}">Ver página para clientes</a></p>
    {% if superadmin %}
    <p><a href="/negocios">Administrar otros negocios</a></p>
    <p><a href="/suscripciones">Administrar suscripciones</a></p>
    {% endif %}
    <form method="POST" action="/logout"><button>Cerrar sesión</button></form>
    </div></main></body></html>
    """, estilo=ESTILO, negocio=negocio, total=total,
    confirmadas=confirmadas, canceladas=canceladas,
    ingresos=ingresos, publico=url_publica(negocio),
    superadmin=session.get("is_superadmin"))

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
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}</head><body><header><h1>Configuración del negocio</h1></header>
    <main><div class="card"><h2>Datos del establecimiento</h2>
    <p>{{mensaje}}</p>
    <form method="POST">
    <label>Nombre del negocio</label>
    <input name="nombre" value="{{n.nombre}}" required maxlength="100">
    <label>WhatsApp</label>
    <input name="telefono" value="{{n.telefono}}" maxlength="20">
    <label>Hora de apertura</label>
    <input type="time" name="apertura" value="{{n.apertura}}" required>
    <label>Hora de cierre</label>
    <input type="time" name="cierre" value="{{n.cierre}}" required>
    <h3>Días de atención</h3>
    {% for numero,dia in dias %}
    <div class="dia"><label>
    <input type="checkbox" name="dias_laborales" value="{{numero}}"
    {% if numero in marcados %}checked{% endif %}>{{dia}}
    </label></div>
    {% endfor %}
    <button>Guardar cambios</button>
    </form>
    <a href="/dashboard">Volver al panel</a>
    </div></main></body></html>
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
    <form method="POST" action="/cancelar/{{c.id}}">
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

    if request.method == "POST":
        nombre = request.form.get("nombre","").strip()
        try:
            duracion = int(request.form.get("duracion","0"))
            precio = float(request.form.get("precio","-1"))
            if not nombre or not 5 <= duracion <= 480 or precio < 0:
                raise ValueError()
            con.execute("""
                INSERT INTO servicios(nombre,duracion,precio,business_id)
                VALUES(?,?,?,?)
            """, (nombre[:100],duracion,precio,negocio_id))
            con.commit()
            mensaje = "Servicio agregado correctamente."
        except ValueError:
            mensaje = "Revisa los datos ingresados."

    servicios = con.execute("""
        SELECT * FROM servicios WHERE business_id=? ORDER BY id
    """, (negocio_id,)).fetchall()
    con.close()

    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}</head><body><header><h1>Servicios del negocio</h1></header>
    <main><div class="card"><h2>Agregar servicio</h2><p>{{mensaje}}</p>
    <form method="POST">
    <label>Nombre</label><input name="nombre" required maxlength="100">
    <label>Duración en minutos</label>
    <input type="number" name="duracion" min="5" max="480" required>
    <label>Precio en pesos</label>
    <input type="number" name="precio" min="0" step="0.01" required>
    <button>Agregar servicio</button></form></div>
    <div class="card"><h2>Servicios registrados</h2>
    {% for s in servicios %}
    <p><b>{{s.nombre}}</b><br>{{s.duracion}} minutos — ${{"%.2f"|format(s.precio)}}</p>
    <a href="/servicio/{{s.id}}/editar">Editar</a>
    <form method="POST" action="/servicio/{{s.id}}/eliminar">
    <button style="background:#b91c1c">Eliminar servicio</button></form>
    {% else %}<p>No hay servicios registrados.</p>{% endfor %}
    </div><a href="/dashboard">Volver al panel</a></main></body></html>
    """, estilo=ESTILO, servicios=servicios, mensaje=mensaje)

@app.route("/servicio/<int:sid>/editar", methods=["GET","POST"])
@requiere_login
def editar_servicio(sid):
    con = db()
    servicio = con.execute("""
        SELECT * FROM servicios WHERE id=? AND business_id=?
    """, (sid,session["business_id"])).fetchone()

    if not servicio:
        con.close()
        return "Servicio no encontrado",404

    mensaje = ""
    if request.method == "POST":
        nombre = request.form.get("nombre","").strip()
        try:
            duracion = int(request.form.get("duracion","0"))
            precio = float(request.form.get("precio","-1"))
            if not nombre or not 5 <= duracion <= 480 or precio < 0:
                raise ValueError()
            con.execute("""
                UPDATE servicios SET nombre=?,duracion=?,precio=?
                WHERE id=? AND business_id=?
            """, (nombre[:100],duracion,precio,sid,session["business_id"]))
            con.commit()
            con.close()
            return redirect("/servicios")
        except ValueError:
            mensaje = "Revisa los datos ingresados."

    con.close()
    return render_template_string("""
    <!DOCTYPE html><html lang="es"><head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    {{estilo|safe}}</head><body><header><h1>Editar servicio</h1></header>
    <main><div class="card"><p>{{mensaje}}</p>
    <form method="POST">
    <label>Nombre</label><input name="nombre" value="{{s.nombre}}" required>
    <label>Duración</label><input type="number" name="duracion" min="5" max="480" value="{{s.duracion}}" required>
    <label>Precio</label><input type="number" name="precio" min="0" step="0.01" value="{{s.precio}}" required>
    <button>Guardar cambios</button></form>
    <a href="/servicios">Volver</a></div></main></body></html>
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

    con.execute("""
        DELETE FROM servicios WHERE id=? AND business_id=?
    """, (sid,session["business_id"]))
    con.commit()
    con.close()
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
    <form method="POST">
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

                <form method="POST">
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
# No modifica ni reinicia los 7 días de prueba existentes.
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
        return {"id": plan["mp_plan_id"], "init_point": plan["init_point"]}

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
    r = requests.post(
        MP_API + "/preapproval_plan",
        headers=mp_headers(), json=payload, timeout=25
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
    """Activa 30 días solo después de que MP reporte la suscripción autorizada."""
    if preapproval.get("status") != "authorized":
        return False
    con = db()
    existente = con.execute("""
        SELECT id,estado FROM pagos_cita_pro
        WHERE mp_preapproval_id=? LIMIT 1
    """, (str(preapproval.get("id") or ""),)).fetchone()
    if existente and existente["estado"] == "suscripcion_activa":
        con.close()
        return True
    ahora = datetime.now()
    fin = ahora + timedelta(days=30)
    con.execute("""
        UPDATE suscripciones
        SET plan='mensual', estado='activa',
            fecha_inicio=?, fecha_fin=?
        WHERE business_id=?
    """, (
        ahora.strftime("%Y-%m-%d %H:%M:%S"),
        fin.strftime("%Y-%m-%d %H:%M:%S"),
        business_id
    ))
    con.execute("""
        UPDATE pagos_cita_pro
        SET estado='suscripcion_activa', actualizado=?
        WHERE mp_preapproval_id=?
    """, (
        ahora.strftime("%Y-%m-%d %H:%M:%S"),
        str(preapproval.get("id") or "")
    ))
    con.execute("""
        INSERT INTO historial_suscripciones
        (business_id,evento,plan,detalle,fecha)
        VALUES(?,?,?,?,?)
    """, (
        business_id, "mes_gratis_mp", "mensual",
        "Mes gratuito iniciado tras autorización de suscripción Mercado Pago",
        ahora.strftime("%Y-%m-%d %H:%M:%S")
    ))
    con.commit()
    con.close()
    return True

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

    if round(monto, 2) != 50.00 or pago.get("currency_id") != "MXN":
        return False, "El monto o la moneda no coinciden"

    con = db()
    orden = con.execute("""
        SELECT * FROM pagos_cita_pro
        WHERE referencia=? AND tipo='inscripcion'
    """, (referencia,)).fetchone()

    if not orden:
        con.close()
        return False, "No existe una orden local para este pago"

    if int(pago.get("external_reference_business_id", orden["business_id"])) != int(orden["business_id"]):
        con.close()
        return False, "El negocio no coincide"

    con.execute("""
        UPDATE pagos_cita_pro
        SET estado='aprobado', mp_payment_id=?, email_pagador=?,
            actualizado=?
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
            VALUES(?,?,'inscripcion',50,'MXN','pendiente',?,?,?)
        """, (referencia, business_id, email, ahora, ahora))
        con.commit()
        con.close()

        payload = {
            "items": [{
                "title": "CITA PRO - Inscripción",
                "description": "Pago único de inscripción",
                "quantity": 1,
                "currency_id": "MXN",
                "unit_price": 50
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
    """Crea una suscripción individual vinculada a una inscripción pagada."""
    con = db()
    orden = con.execute("""
        SELECT * FROM pagos_cita_pro
        WHERE referencia=? AND tipo='inscripcion' AND estado='aprobado'
    """, (referencia,)).fetchone()
    con.close()

    if not orden:
        raise RuntimeError("No existe una inscripción aprobada para esta referencia")

    if orden["mp_preapproval_id"]:
        existente = mp_obtener_preapproval(orden["mp_preapproval_id"])
        if existente.get("init_point"):
            return existente

    plan = mp_obtener_o_crear_plan()
    base = mp_base_url()
    payload = {
        "preapproval_plan_id": str(plan["id"]),
        "external_reference": referencia,
        "payer_email": orden["email_pagador"],
        "back_url": base + "/mp/suscripcion-retorno"
    }
    r = requests.post(
        MP_API + "/preapproval",
        headers=mp_headers(), json=payload, timeout=25
    )
    r.raise_for_status()
    sub = r.json()

    if not sub.get("id") or not sub.get("init_point"):
        raise RuntimeError("Mercado Pago no devolvió la autorización individual")

    con = db()
    con.execute("""
        UPDATE pagos_cita_pro
        SET mp_preapproval_id=?, actualizado=?
        WHERE referencia=? AND estado='aprobado'
    """, (
        str(sub["id"]),
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        referencia
    ))
    con.commit()
    con.close()
    return sub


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
        referencia = str(sub.get("external_reference") or "")
        if not referencia.startswith("CITAPRO-INS-"):
            return "La referencia de suscripción no es válida.", 400

        con = db()
        orden = con.execute("""
            SELECT * FROM pagos_cita_pro
            WHERE referencia=? AND tipo='inscripcion'
              AND estado IN ('aprobado','suscripcion_activa')
        """, (referencia,)).fetchone()
        if not orden:
            con.close()
            return "No se encontró la inscripción pagada asociada.", 404

        con.execute("""
            UPDATE pagos_cita_pro SET mp_preapproval_id=?, actualizado=?
            WHERE referencia=?
        """, (
            str(preapproval_id),
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            referencia
        ))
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
    if secret:
        # Validación HMAC SHA-256 de la firma documentada por Mercado Pago.
        firma = request.headers.get("x-signature", "")
        request_id = request.headers.get("x-request-id", "")
        data_id = request.args.get("data.id") or request.args.get("id") or ""
        campos = {}
        for parte in firma.split(","):
            if "=" in parte:
                k, v = parte.strip().split("=", 1)
                campos[k] = v
        ts, v1 = campos.get("ts"), campos.get("v1")
        if not (ts and v1 and request_id and data_id):
            return "Firma incompleta", 401
        manifiesto = f"id:{data_id};request-id:{request_id};ts:{ts};"
        esperado = hmac.new(
            secret.encode(), manifiesto.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(esperado, v1):
            return "Firma inválida", 401

    datos = request.get_json(silent=True) or {}
    tipo = datos.get("type") or request.args.get("type")
    data_id = (datos.get("data") or {}).get("id") or request.args.get("data.id")
    try:
        if tipo == "payment" and data_id:
            mp_procesar_pago(data_id)
        elif tipo in ("subscription_preapproval", "preapproval") and data_id:
            sub = mp_obtener_preapproval(data_id)
            referencia = str(sub.get("external_reference") or "")
            con = db()
            orden = con.execute("""
                SELECT * FROM pagos_cita_pro
                WHERE referencia=? AND tipo='inscripcion'
                  AND estado IN ('aprobado','suscripcion_activa')
            """, (referencia,)).fetchone()
            if orden:
                business_id = int(orden["business_id"])
                con.execute("""
                    UPDATE pagos_cita_pro SET mp_preapproval_id=?, actualizado=?
                    WHERE id=?
                """, (
                    str(data_id), datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    orden["id"]
                ))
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
            con = db()
            orden = con.execute("""
                SELECT business_id FROM pagos_cita_pro
                WHERE mp_preapproval_id=? LIMIT 1
            """, (preapproval_id,)).fetchone()
            try:
                monto_recurrente = float(factura.get("transaction_amount", 0))
            except (TypeError, ValueError):
                monto_recurrente = 0
            if (orden
                    and str(pago_factura.get("status")) == "approved"
                    and round(monto_recurrente, 2) == 100.00
                    and factura.get("currency_id") == "MXN"):
                ya = con.execute("""
                    SELECT 1 FROM cita_pro_mp_eventos WHERE mp_event_id=?
                """, (str(data_id),)).fetchone()
                if not ya:
                    business_id = int(orden["business_id"])
                    ahora = datetime.now()
                    fila = con.execute("""
                        SELECT fecha_fin FROM suscripciones WHERE business_id=?
                    """, (business_id,)).fetchone()
                    try:
                        fecha_fin = datetime.fromisoformat(fila["fecha_fin"])
                    except Exception:
                        fecha_fin = ahora
                    inicio_extension = fecha_fin if fecha_fin > ahora else ahora
                    nuevo_fin = inicio_extension + timedelta(days=30)
                    con.execute("""
                        UPDATE suscripciones SET plan='mensual',estado='activa',
                        fecha_fin=? WHERE business_id=?
                    """, (
                        nuevo_fin.strftime("%Y-%m-%d %H:%M:%S"), business_id
                    ))
                    con.execute("""
                        INSERT INTO cita_pro_mp_eventos
                        (mp_event_id,business_id,tipo,estado,creado)
                        VALUES(?,?,?,'aprobado',?)
                    """, (
                        str(data_id), business_id, "mensualidad",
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
