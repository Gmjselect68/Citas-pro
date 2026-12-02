#!/data/data/com.termux/files/usr/bin/bash
set -e

cd ~/cita_pro

FECHA=$(date +%Y%m%d_%H%M%S)
cp app.py "app.py.respaldo_integral_$FECHA"
cp citas.db "citas.db.respaldo_integral_$FECHA"

cat > app.py.nuevo <<'PYAPP'
from flask import Flask, request, redirect, render_template_string, flash, session, jsonify, url_for
import sqlite3
import os
import secrets
import re
import unicodedata
from functools import wraps
from datetime import datetime, timedelta

app = Flask(__name__)
SECRET_FILE = "cita_pro.secret"

if os.path.exists(SECRET_FILE):
    with open(SECRET_FILE, "r") as f:
        app.secret_key = f.read().strip()
else:
    with open(SECRET_FILE, "w") as f:
        f.write(secrets.token_hex(32))

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax"
)

DB = "citas.db"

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

    con.execute("CREATE INDEX IF NOT EXISTS idx_citas_negocio ON citas(business_id,inicio)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_servicios_negocio ON servicios(business_id)")
    con.commit()
    con.close()

def requiere_login(func):
    @wraps(func)
    def protegida(*args, **kwargs):
        if "admin_id" not in session:
            return redirect("/login")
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
    return crear_pagina_publica(negocio)

@app.route("/b/<slug>")
def public_business(slug):
    negocio = obtener_negocio(slug)
    if not negocio:
        return "Negocio no encontrado", 404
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

@app.route("/disponibilidad/<slug>")
def disponibilidad(slug):
    negocio = obtener_negocio(slug)
    if not negocio:
        return jsonify({"horarios": []}), 404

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
    </form></div></main></body></html>
    """, estilo=ESTILO, mensaje=mensaje)

@app.route("/logout", methods=["POST"])
@requiere_login
def logout():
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

if __name__ == "__main__":
    preparar()
    app.run(host="127.0.0.1",port=5001,debug=False)
PYAPP

python - <<'PY'
from pathlib import Path
compile(Path("app.py.nuevo").read_text(encoding="utf-8"), "app.py.nuevo", "exec")
print("Código revisado: sintaxis correcta.")
PY

mv app.py.nuevo app.py

if ! python -c "import app; app.preparar(); print('Base de datos actualizada correctamente.')"; then
    echo "ERROR: se restaurará la versión anterior."
    cp "app.py.respaldo_integral_$FECHA" app.py
    cp "citas.db.respaldo_integral_$FECHA" citas.db
    exit 1
fi

python - <<'PY'
import app
c = app.db()
print("Negocios:", c.execute("SELECT id,nombre,slug FROM negocios").fetchall())
print("Administradores:", c.execute("SELECT usuario,business_id,is_superadmin FROM administradores").fetchall())
print("Servicios:", c.execute("SELECT id,nombre,business_id FROM servicios").fetchall())
print("Rutas:", sorted(str(r) for r in app.app.url_map.iter_rules()))
c.close()
PY

echo ""
echo "ACTUALIZACIÓN TERMINADA."
echo "Respaldo creado: app.py.respaldo_integral_$FECHA"
echo "Respaldo creado: citas.db.respaldo_integral_$FECHA"
echo "Para iniciar: python app.py"
