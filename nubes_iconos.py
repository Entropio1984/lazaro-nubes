#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Íconos de estado de Lázaro Nubes en el explorador de archivos.

Cada archivo y carpeta de tus nubes lleva encima un ícono pequeño que dice dónde está:

  ✔ verde               sincronizado: está en este equipo y en la nube, iguales
  flechas moradas       sincronizando: se está subiendo o descargando en este momento
  nube azul             en la nube: se descarga cuando lo abres (hace falta Internet)
  computador naranja    en local: solo está en este equipo, todavía no se ha subido

Thunar, Nautilus, Nemo, Caja, PCManFM y PCManFM-Qt ya saben dibujar «emblemas»: los que
cada archivo tenga anotados en gvfs (atributo metadata::emblems). Aquí se averigua el
estado y se anota; no se cambia ningún archivo ni se sube nada a la nube. Dolphin no mira
esas anotaciones: para él hay un complemento aparte (carpeta «dolphin») que pregunta el
estado por un canal local.

De dónde sale el estado:
- Nube montada: por cada archivo que se abre, rclone apunta en ~/.cache/rclone/vfsMeta qué
  partes ya descargó y si falta subirlo. Lo que no está ahí, está solo en la nube. Lo que
  se está moviendo en este momento lo dice el propio rclone por su canal de control.
- Carpeta sincronizada: se compara con la lista que dejó la última sincronización en
  ~/.cache/rclone/bisync. Lo que no está en la lista, o cambió después, no se ha subido:
  está en local hasta que la siguiente sincronización empieza a copiar.
Sin Internet nada está en camino, aunque rclone lo siga intentando: se queda en local.

Solo se atienden las carpetas que un explorador tiene abiertas en pantalla, y solo cuando
el kernel avisa (inotify) de que algo cambió: mientras tanto no se gasta procesador. A
rclone solo se le pregunta mientras queda algo por subir o bajar.

Lo usa el icono del área de notificaciones (nubes_bandeja.py). A mano:
    nubes_iconos.py --quitar        quita los íconos de todos los archivos (al desinstalar)
"""

import ast
import calendar
import ctypes
import json
import os
import queue
import re
import select
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
from collections import Counter, OrderedDict, namedtuple
from urllib.parse import quote, unquote

DIR_APP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DIR_APP)
import nubes_rclone as nr  # noqa: E402

try:
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
except (ImportError, ValueError):
    Gio = GLib = None

SINCRONIZADO, SINCRONIZANDO, NUBE, LOCAL = "sincronizado", "sincronizando", "nube", "local"
EMBLEMAS = {SINCRONIZADO: "emblem-nubes-sincronizado",
            SINCRONIZANDO: "emblem-nubes-sincronizando",
            NUBE: "emblem-nubes-nube",
            LOCAL: "emblem-nubes-local"}
NUESTROS = frozenset(EMBLEMAS.values())
# Exploradores que dibujan los emblemas de gvfs
CON_EMBLEMAS = {"thunar", "nautilus", "nemo", "caja", "pcmanfm", "pcmanfm-qt"}
SIGNIFICADO = [(SINCRONIZADO, "Sincronizado: en este equipo y en la nube"),
               (SINCRONIZANDO, "Sincronizando: subiendo o descargando ahora"),
               (NUBE, "En la nube: se descarga al abrirlo"),
               (LOCAL, "En local: solo en este equipo, aún sin subir")]

# Cada ícono tiene su propia silueta (no solo su color) para distinguirlos también en las
# vistas de lista, donde miden unos 10 píxeles, y si no se distinguen bien los colores
DIR_EMBLEMAS = os.path.join(nr.XDG_DATA, "icons", "hicolor", "scalable", "emblems")
DIBUJOS = {
    "emblem-nubes-sincronizado":
        '<circle cx="32" cy="32" r="28" fill="#16a34a" stroke="#fff" stroke-width="6"/>'
        '<path d="M19 33l9.5 9.5L45 23" stroke="#fff" stroke-width="8" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/>',
    "emblem-nubes-sincronizando":
        '<circle cx="32" cy="32" r="27" fill="#fff"/>'
        '<path d="M53.6 11.2L37.0 27.1L55.4 29.6z'
        'M10.4 52.8L27.0 36.9L8.6 34.4z" fill="#fff" stroke="#fff" '
        'stroke-width="6" stroke-linejoin="round"/>'
        '<path d="M13.6 30.1A18.5 18.5 0 0 1 46.8 20.9'
        'M50.4 33.9A18.5 18.5 0 0 1 17.2 43.1" stroke="#7c3aed" stroke-width="10" fill="none"/>'
        '<path d="M53.6 11.2L37.0 27.1L55.4 29.6z'
        'M10.4 52.8L27.0 36.9L8.6 34.4z" fill="#7c3aed"/>',
    "emblem-nubes-nube":
        '<path d="M16 54a14.5 14.5 0 0 1-1.5-28.9A20.5 20.5 0 0 1 50 23.5 15.5 15.5 0 0 1 '
        '47.5 54z" fill="#2563eb" stroke="#fff" stroke-width="6" stroke-linejoin="round"/>',
    "emblem-nubes-local":
        '<path d="M9 6h46a6 6 0 0 1 6 6v28a6 6 0 0 1-6 6H41v5h6a3.5 3.5 0 0 1 0 9H17a3.5 3.5 0 0 '
        '1 0-9h6v-5H9a6 6 0 0 1-6-6V12a6 6 0 0 1 6-6z" fill="#ea580c" stroke="#fff" '
        'stroke-width="5" stroke-linejoin="round"/>'
        '<rect x="12" y="15" width="40" height="22" rx="1.5" fill="#fff"/>',
}

CACHE_RCLONE = os.path.join(nr.XDG_CACHE, "rclone")
ARCHIVO_REGISTRO = os.path.join(nr.DIR_LOGS, "iconos.json")

TOLERANCIA = 2               # segundos: Dropbox y las memorias USB redondean las fechas
PAUSAS = (0.3, 1.0, 3.0)     # cuándo mirar si la carpeta recién abierta está en pantalla
AGRUPAR = 0.4                # segundos que se juntan los cambios antes de atenderlos
REPETIR = 2.0                # como mucho se repasa una carpeta entera cada tanto
PREGUNTAR = 1.0              # cada cuánto se le pregunta a rclone qué está subiendo o bajando
PREGUNTAR_LENTO = 5.0        # ... si hay algo por subir pero no se mueve (sin Internet)
SEGUIR = 15                  # segundos que se sigue preguntando después del último cambio
REINTENTO = 256 * 1024       # bytes: tras un fallo, menos que esto no ha salido del equipo
ATASCO = 120                 # segundos sin que pase nada para dejar de darlo por «en camino»
MAX_VIGILADAS = 400          # carpetas vigiladas por nube (el kernel tiene un límite)
MAX_DUDOSAS = 64             # carpetas recién abiertas que se siguen a la vez
MAX_DOLPHIN = 40             # carpetas por nube que se atienden para Dolphin
MAX_DE_UN_PROGRAMA = 1000    # quien vigila más carpetas que estas es un buscador de archivos
MAX_CACHE = 1000             # carpetas de la caché de rclone que se vigilan
MAX_REGISTRO = 1000          # carpetas marcadas que se recuerdan por nube
MAX_NUEVOS = 1000            # archivos recién llegados que se recuerdan por nube


# ==========================================================================
#  Anotar los íconos (gvfs)
# ==========================================================================

Archivo = namedtuple("Archivo", "rel carpeta tam mtime modo emblemas")
ATRIBUTOS = ("standard::name,standard::type,standard::size,time::modified,unix::mode,"
             "metadata::emblems")


def instalar_iconos():
    """Deja los dibujos en el tema de iconos del usuario."""
    os.makedirs(DIR_EMBLEMAS, exist_ok=True)
    nuevos = False
    for nombre, cuerpo in DIBUJOS.items():
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">%s</svg>\n' % cuerpo
        ruta = os.path.join(DIR_EMBLEMAS, nombre + ".svg")
        try:
            with open(ruta, encoding="utf-8") as f:
                if f.read() == svg:
                    continue
        except OSError:
            pass
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(svg)
        nuevos = True
    if nuevos:
        # Los exploradores que ya están abiertos solo miran la fecha de esta carpeta
        # para saber si hay iconos nuevos
        os.utime(os.path.dirname(os.path.dirname(DIR_EMBLEMAS)))


def disponible():
    """True si los emblemas se pueden anotar en este sistema (PyGObject y gvfs)."""
    if Gio is None:
        return False
    try:
        espacios = Gio.File.new_for_path(nr.HOME).query_writable_namespaces(None)
        return espacios.lookup("metadata") is not None
    except GLib.Error:
        return False


def _archivo(rel, info):
    """Datos de un archivo, o None si es un enlace o algo especial (no van a la nube)."""
    tipo = info.get_file_type()
    if tipo not in (Gio.FileType.REGULAR, Gio.FileType.DIRECTORY):
        return None
    return Archivo(rel, tipo == Gio.FileType.DIRECTORY, info.get_size(),
                   info.get_attribute_uint64("time::modified"),
                   info.get_attribute_uint32("unix::mode"),
                   list(info.get_attribute_stringv("metadata::emblems") or []))


def listar(raiz, rel=""):
    """Contenido de una carpeta: primero las subcarpetas y todo por nombre, como en pantalla."""
    lista = []
    enumerador = Gio.File.new_for_path(os.path.join(raiz, rel)).enumerate_children(
        ATRIBUTOS, Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None)
    try:
        while True:
            info = enumerador.next_file(None)
            if info is None:
                break
            archivo = _archivo(os.path.join(rel, info.get_name()), info)
            if archivo:
                lista.append(archivo)
    finally:
        enumerador.close(None)
    lista.sort(key=lambda a: (not a.carpeta, a.rel.lower()))
    return lista


def consultar(raiz, rel):
    """Datos de un solo archivo, o None si ya no está."""
    try:
        return _archivo(rel, Gio.File.new_for_path(os.path.join(raiz, rel)).query_info(
            ATRIBUTOS, Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None))
    except GLib.Error:
        return None


def anotar(raiz, archivo, emblemas):
    """Cambia los emblemas de un archivo y avisa a los exploradores que lo muestran."""
    ruta = os.path.join(raiz, archivo.rel)
    destino = Gio.File.new_for_path(ruta)
    if emblemas:
        info = Gio.FileInfo()
        info.set_attribute_stringv("metadata::emblems", emblemas)
        destino.set_attributes_from_info(info, Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None)
    else:
        destino.set_attribute("metadata::emblems", Gio.FileAttributeType.INVALID, None,
                              Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None)
    # Las anotaciones de gvfs no se ven en una ventana ya abierta hasta que el archivo
    # «cambia». Ponerle los mismos permisos que tiene no cambia nada, pero el kernel avisa.
    try:
        os.chmod(ruta, stat.S_IMODE(archivo.modo))
    except OSError:
        pass                     # archivo de otra persona: el ícono se verá al volver a entrar


def quitar(raiz, archivo):
    """Quita nuestro ícono y deja los emblemas que haya puesto la persona."""
    otros = [e for e in archivo.emblemas if e not in NUESTROS]
    if otros != archivo.emblemas:
        try:
            anotar(raiz, archivo, otros)
        except GLib.Error:
            pass                     # lo borraron mientras tanto


def borrar_rastro(raiz):
    """Borra de gvfs todo lo anotado dentro de una nube montada, aunque ya no lo esté.
    gvfs guarda ahí los nombres de los archivos."""
    if Gio is None:
        return
    arbol = os.path.join(nr.XDG_DATA, "gvfs-metadata", "root")
    if not os.path.exists(arbol):
        return
    try:
        Gio.bus_get_sync(Gio.BusType.SESSION, None).call_sync(
            "org.gtk.vfs.Metadata", "/org/gtk/vfs/metadata", "org.gtk.vfs.Metadata", "Remove",
            GLib.Variant("(ayay)", (os.fsencode(arbol) + b"\0",
                                    os.fsencode(os.path.realpath(raiz)) + b"\0")),
            None, Gio.DBusCallFlags.NONE, 5000, None)
    except GLib.Error as e:
        print("Íconos: no se pudo borrar lo anotado en gvfs:", e.message, file=sys.stderr)


# ==========================================================================
#  Avisos del kernel (inotify)
# ==========================================================================

IN_CLOSE_WRITE, IN_OPEN, IN_MOVED_FROM, IN_MOVED_TO = 0x8, 0x20, 0x40, 0x80
IN_CREATE, IN_DELETE, IN_MOVE_SELF = 0x100, 0x200, 0x800
IN_UNMOUNT, IN_Q_OVERFLOW, IN_IGNORED = 0x2000, 0x4000, 0x8000
IN_ONLYDIR, IN_EXCL_UNLINK, IN_ISDIR = 0x1000000, 0x4000000, 0x40000000
CAMBIOS = IN_CLOSE_WRITE | IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO

_LINEA_INOTIFY = re.compile(rb"^inotify wd:([0-9a-f]+) ino:([0-9a-f]+) sdev:([0-9a-f]+)", re.M)


class Inotify:
    """inotify directo: el de Gio no dice cuándo se abre una carpeta."""

    def __init__(self):
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "no se pudo usar inotify")
        self.vigilados = set()

    def vigilar(self, ruta, mascara):
        """Número de vigilancia, o None si no se pudo (no existe, límite del kernel…)."""
        wd = self.libc.inotify_add_watch(self.fd, os.fsencode(ruta),
                                         mascara | IN_ONLYDIR | IN_EXCL_UNLINK)
        if wd < 0:
            return None
        self.vigilados.add(wd)
        return wd

    def soltar(self, wd):
        self.vigilados.discard(wd)
        self.libc.inotify_rm_watch(self.fd, wd)

    def leer(self):
        """Avisos pendientes: [(vigilancia, máscara, nombre)]."""
        avisos = []
        while True:
            try:
                datos = os.read(self.fd, 65536)
            except (BlockingIOError, InterruptedError):
                return avisos
            pos = 0
            while pos < len(datos):
                wd, mascara, _cookie, largo = struct.unpack_from("iIII", datos, pos)
                pos += 16
                nombre = os.fsdecode(datos[pos:pos + largo].rstrip(b"\0"))
                pos += largo
                if mascara & IN_IGNORED:
                    self.vigilados.discard(wd)
                avisos.append((wd, mascara, nombre))

    def claves(self):
        """{vigilancia: (inodo, disco)} tal como los numera el kernel."""
        encontradas = _leer_fdinfo("/proc/self/fdinfo/%d" % self.fd)
        # Según la versión del kernel, el número va en hexadecimal o en decimal
        for base in (16, 10):
            try:
                claves = {int(wd, base): clave for wd, clave in encontradas}
            except ValueError:
                continue
            if self.vigilados.issuperset(claves):
                break
        return claves

    def cerrar(self):
        os.close(self.fd)


def _leer_fdinfo(ruta):
    """[(número, (inodo, disco))] de lo que se vigila con ese inotify."""
    try:
        with open(ruta, "rb") as f:
            return [(wd, (ino, disco)) for wd, ino, disco in _LINEA_INOTIFY.findall(f.read())]
    except OSError:
        return []


class Mirones:
    """Dice qué carpetas están abiertas en pantalla. Un explorador le pide al kernel que le
    avise de los cambios de la carpeta que muestra, y eso queda a la vista en /proc. Así no se
    pierde tiempo con lo que recorren un buscador, una copia de seguridad o rclone."""

    def __init__(self):
        self.candado = threading.Lock()
        self.conocidos = set()        # programas que ya mostraron alguna carpeta nuestra

    @staticmethod
    def _vigila(pid):
        claves = set()
        try:
            for fd in os.listdir("/proc/%s/fd" % pid):
                if os.readlink("/proc/%s/fd/%s" % (pid, fd)) == "anon_inode:inotify":
                    claves.update(c for _wd, c in
                                  _leer_fdinfo("/proc/%s/fdinfo/%s" % (pid, fd)))
        except OSError:
            pass                      # terminó, o es de otra persona
        return claves if len(claves) <= MAX_DE_UN_PROGRAMA else set()

    def ven(self, claves, a_fondo=True):
        """Cuáles de esas carpetas (inodo, disco) está mostrando algún programa."""
        vistas = set()
        with self.candado:
            for pid in list(self.conocidos):
                suyas = self._vigila(pid)
                if not suyas:
                    self.conocidos.discard(pid)
                vistas |= suyas & claves
            if not a_fondo or vistas == claves:
                return vistas
            yo, uid = str(os.getpid()), os.getuid()
            for pid in os.listdir("/proc"):
                if not pid.isdigit() or pid == yo or pid in self.conocidos:
                    continue
                try:
                    if os.stat("/proc/" + pid).st_uid != uid:
                        continue
                except OSError:
                    continue
                suyas = self._vigila(pid) & claves
                if suyas:
                    self.conocidos.add(pid)
                    vistas |= suyas
        return vistas


# ==========================================================================
#  Estado de cada archivo: nube montada
# ==========================================================================

def descargado_entero(trozos, tam):
    """True si los trozos descargados cubren el archivo de principio a fin."""
    fin = 0
    for t in sorted(trozos or [], key=lambda t: t.get("Pos", 0)):
        if t.get("Pos", 0) > fin:
            return False
        fin = max(fin, t.get("Pos", 0) + t.get("Size", 0))
    return fin >= tam


_HUELLA = re.compile(r"(-?\d+)(?:,(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d))?")


def misma_version(huella, tam, mtime):
    """True si lo descargado corresponde a lo que hay ahora en la nube. La huella que apunta
    rclone es «tamaño,fecha[,suma]»; si no conoce el tamaño (documentos de Google), pone -1."""
    m = _HUELLA.match(huella or "")
    if not m or int(m.group(1)) != tam:
        return False
    if not m.group(2):
        return True
    fecha = calendar.timegm(time.strptime(m.group(2), "%Y-%m-%d %H:%M:%S"))
    return abs(fecha - mtime) <= TOLERANCIA


def se_ven_huecos(carpeta):
    """True si en ese disco se puede saber qué partes de un archivo faltan por escribir."""
    try:
        with tempfile.TemporaryFile(dir=carpeta) as f:
            f.truncate(1 << 20)
            return os.lseek(f.fileno(), 0, os.SEEK_HOLE) == 0
    except (OSError, AttributeError):
        return False


class FuenteMontada:
    """Estado de los archivos de una nube montada, según la caché de rclone."""

    MASCARA = CAMBIOS

    def __init__(self, nombre):
        self.nombre = nombre
        self.meta = None
        self.leidos = {}              # archivo -> (firma, lo que dice rclone)
        self.en_camino = set()        # los que rclone está subiendo o bajando ahora mismo
        self.avances = {}             # archivo -> (bytes que lleva, desde cuándo, si ya falló)
        self.a_medias = {}            # archivo -> tamaño: descargados solo en parte
        self.ino = None
        self.wds = {}                 # vigilancia -> carpeta (relativa)

    # -------------------------- caché de rclone --------------------------
    def _buscar_cache(self):
        """Dónde apunta rclone el estado de esta nube y dónde guarda lo descargado. Se le
        pregunta a él (la ruta cambia si la conexión se montó con otras opciones); si no
        contesta, las de siempre."""
        disco = _preguntar_rclone(self.nombre, "vfs/stats").get("diskCache") or {}
        return (disco.get("pathMeta") or os.path.join(CACHE_RCLONE, "vfsMeta", self.nombre),
                disco.get("path") or os.path.join(CACHE_RCLONE, "vfs", self.nombre))

    def preparar(self, ino):
        self.ino = ino
        self.meta, self.copias = self._buscar_cache()
        self.huecos = se_ven_huecos(os.path.dirname(self.copias))
        self._vigilar_rama("")

    def _vigilar_rama(self, rel):
        """Vigila una carpeta de la caché y las de dentro. Devuelve los archivos que tiene."""
        archivos = []
        for raiz, _dirs, nombres in os.walk(os.path.join(self.meta, rel)):
            carpeta = os.path.relpath(raiz, self.meta)
            carpeta = "" if carpeta == "." else carpeta
            if len(self.wds) < MAX_CACHE:
                wd = self.ino.vigilar(raiz, self.MASCARA)
                if wd is not None:
                    self.wds[wd] = carpeta
            archivos += [os.path.join(carpeta, n) for n in nombres]
        return archivos

    def aviso(self, wd, mascara, nombre):
        """Archivos afectados por un aviso del kernel, o None si no era de la caché."""
        carpeta = self.wds.get(wd)
        if carpeta is None:
            return None
        if mascara & IN_IGNORED:
            del self.wds[wd]
            return []
        if not nombre:
            return []
        rel = os.path.join(carpeta, nombre)
        if not mascara & IN_ISDIR:
            # Al crearlo todavía está vacío: se atiende cuando rclone termina de escribirlo
            return [] if mascara & IN_CREATE else [rel]
        for otro, c in list(self.wds.items()):
            if c == rel or c.startswith(rel + "/"):
                del self.wds[otro]
                self.ino.soltar(otro)
        return [rel] + (self._vigilar_rama(rel) if mascara & (IN_CREATE | IN_MOVED_TO) else [])

    def _leer(self, rel):
        """Lo que apuntó rclone de ese archivo, o None si no lo ha descargado."""
        ruta = os.path.join(self.meta, rel)
        for _ in range(4):
            try:
                st = os.stat(ruta)
                firma = (st.st_mtime_ns, st.st_size, st.st_ino)
                previo = self.leidos.get(rel)
                if previo and previo[0] == firma:
                    return previo[1]
                with open(ruta, "rb") as f:
                    datos = json.loads(f.read().decode("utf-8", "replace"))
                self.leidos[rel] = (firma, datos)
                return datos
            except OSError:
                self.leidos.pop(rel, None)
                return None
            except ValueError:
                time.sleep(0.03)      # rclone lo está escribiendo en este momento
        return None

    # ---------------------- lo que se está moviendo ----------------------
    def movimientos(self):
        """Pregunta a rclone qué está subiendo o bajando. Devuelve los archivos que empezaron
        o terminaron desde la última vez."""
        reloj, ahora, avances = time.monotonic(), set(), {}
        for t in _preguntar_rclone(self.nombre, "core/stats").get("transferring") or ():
            rel, lleva = t.get("name") or "", t.get("bytes") or 0
            antes, desde, fallo = self.avances.get(rel, (0, reloj, False))
            # Sin Internet rclone sigue insistiendo y lo da por «en curso», pero no sale nada
            # del equipo: el contador no arranca, o vuelve atrás en cada intento y se atasca.
            # Al bajar no es un fallo: es que ahora se está leyendo otra parte del archivo.
            if lleva < antes:
                fallo = bool((self._leer(rel) or {}).get("Dirty"))
            elif lleva >= REINTENTO:
                fallo = False
            if lleva != antes:
                desde = reloj
            avances[rel] = (lleva, desde, fallo)
            if rel and lleva and not fallo and reloj - desde < ATASCO:
                ahora.add(rel)
        cambiaron, self.en_camino, self.avances = ahora ^ self.en_camino, ahora, avances
        # Los pequeños se bajan entre una pregunta y la siguiente: no se llegan a ver en camino
        cambiaron |= {rel for rel, tam in self.a_medias.items()
                      if rel not in ahora and self._sin_huecos(rel, tam)}
        return cambiaron

    def espera(self, reciente):
        """Segundos hasta volver a preguntar, o None si ya no queda nada por moverse."""
        if self.en_camino or reciente:
            return PREGUNTAR
        disco = _preguntar_rclone(self.nombre, "vfs/stats").get("diskCache") or {}
        quedan = self.avances or disco.get("uploadsQueued") or disco.get("uploadsInProgress")
        return PREGUNTAR_LENTO if quedan else None

    # ------------------------------ estado ------------------------------
    def _sin_huecos(self, rel, tam):
        """True si la copia ya está entera. rclone no lo apunta hasta unos segundos después de
        que se cierre el archivo; mientras tanto, lo que falta por bajar son huecos."""
        if not self.huecos:
            return False
        try:
            with open(os.path.join(self.copias, rel), "rb", buffering=0) as f:
                return (os.fstat(f.fileno()).st_size >= tam
                        and os.lseek(f.fileno(), 0, os.SEEK_HOLE) >= tam)
        except OSError:
            return False

    def archivo(self, rel, tam, mtime):
        datos = self._leer(rel) or {}
        self.a_medias.pop(rel, None)
        if datos.get("Dirty"):
            return SINCRONIZANDO if rel in self.en_camino else LOCAL
        if datos and misma_version(datos.get("Fingerprint"), tam, mtime):
            if (descargado_entero(datos.get("Rs"), datos.get("Size", 0))
                    or (rel not in self.en_camino and self._sin_huecos(rel, tam))):
                return SINCRONIZADO
            self.a_medias[rel] = tam
        return SINCRONIZANDO if rel in self.en_camino else NUBE

    def carpeta(self, rel, listar_en):
        """Sincronizando si dentro se mueve algo; en local si hay algo por subir;
        sincronizada si está todo descargado."""
        if any(r.startswith(rel + "/") for r in self.en_camino):
            return SINCRONIZANDO
        hay = False
        for raiz, _dirs, nombres in os.walk(os.path.join(self.meta, rel)):
            for n in nombres:
                hay = True
                datos = self._leer(os.path.relpath(os.path.join(raiz, n), self.meta))
                if datos and datos.get("Dirty"):
                    return LOCAL
        # Sin nada descargado no hace falta mirar qué contiene: eso preguntaría a Internet
        return SINCRONIZADO if hay and self._completa(rel, listar_en) else NUBE

    def _completa(self, rel, listar_en):
        contenido = [a for a in listar_en(rel) if not nr.ignorar_archivo(a.rel)]
        for a in contenido:
            if not a.carpeta and self.archivo(a.rel, a.tam, a.mtime) != SINCRONIZADO:
                return False
        return all(self._completa(a.rel, listar_en) for a in contenido if a.carpeta)

    # ------------------------------ avisos ------------------------------
    def al_dia(self):
        if not self.wds:              # rclone todavía no había creado su caché
            self._vigilar_rama("")
        return ()

    def cambiaron(self, _rels):
        return ()

    def descansar(self):
        """Ningún explorador muestra la nube: al volver se pregunta todo otra vez."""
        self.en_camino, self.avances, self.a_medias = set(), {}, {}

    def candidatas(self):
        """Carpetas con algo descargado: es fácil que se vuelvan a abrir."""
        return [c for c in self.wds.values() if c][:MAX_VIGILADAS // 4]


def _preguntar_rclone(nombre, orden, espera=3):
    """Respuesta de la nube montada por su canal de control (el de la precarga), o {}."""
    import http.client

    class Conexion(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(espera)
            self.sock.connect(nr.socket_control(nombre))
    conexion = Conexion("localhost")
    try:
        conexion.request("POST", "/" + orden, body="{}",
                         headers={"Content-Type": "application/json"})
        return json.loads(conexion.getresponse().read().decode("utf-8", "replace"))
    except (OSError, ValueError, http.client.HTTPException):
        return {}
    finally:
        conexion.close()


# ==========================================================================
#  Estado de cada archivo: carpeta sincronizada
# ==========================================================================

_LINEA_LISTA = re.compile(r'^(\S) +(-?\d+) \S+ \S+ (\d{4}-\d\d-\d\d)T(\d\d):(\d\d):(\d\d)\S* (".*")$')


def leer_lista_bisync(ruta):
    """({archivo: (tamaño, fecha)}, {carpetas}) de la última sincronización."""
    archivos, carpetas, dias = {}, set(), {}
    with open(ruta, encoding="utf-8", errors="surrogateescape") as f:
        for linea in f:
            m = _LINEA_LISTA.match(linea)
            if not m:
                continue
            tipo, tam, dia, h, minuto, s, nombre = m.groups()
            if "\\" in nombre:
                try:
                    nombre = ast.literal_eval(nombre)
                except (ValueError, SyntaxError):
                    continue
            else:
                nombre = nombre[1:-1]
            if tipo == "d":
                carpetas.add(nombre)
                continue
            if dia not in dias:
                dias[dia] = calendar.timegm(time.strptime(dia, "%Y-%m-%d"))
            archivos[nombre] = (int(tam), dias[dia] + int(h) * 3600 + int(minuto) * 60 + int(s))
    return archivos, carpetas


def _nombre_bisync(texto):
    """Cómo convierte rclone una ruta en el nombre de su archivo de lista."""
    return re.sub(r"[\s\\/:?*]", "_", texto.strip("\\/"), flags=re.ASCII)


class FuenteSincronizada:
    """Estado de una carpeta sincronizada, según la lista de la última sincronización."""

    def __init__(self, nombre, raiz, en_curso):
        self.nombre, self.raiz, self.en_curso = nombre, raiz, en_curso
        self.desde = 0.0              # cuándo empezó la sincronización en curso
        self.en_camino = False        # True cuando ya está copiando
        self.firma = None             # de la lista leída
        self.archivos, self.carpetas = {}, set()
        self.pendientes = None        # lo que falta por subir (None: sin calcular)
        self.con_pendientes = Counter()

    # -------------------------- lista de rclone --------------------------
    def _listas(self, cual):
        """Las que tiene rclone de esta carpeta y esta nube: [(ruta, os.stat)]."""
        carpeta = os.path.join(CACHE_RCLONE, "bisync")
        patron = re.compile(
            re.escape(_nombre_bisync(self.raiz)) + r"\.\." + re.escape(_nombre_bisync(self.nombre)) +
            r"(\{[^}]*\})?_?\." + cual)
        listas = []
        try:
            for n in os.listdir(carpeta):
                if patron.fullmatch(n):
                    listas.append((os.path.join(carpeta, n), os.stat(os.path.join(carpeta, n))))
        except OSError:
            pass                      # todavía no hay ninguna, o la está cambiando
        return listas

    def _buscar_lista(self):
        mejor = None
        for ruta, st in self._listas(r"path1\.lst(-err)?"):
            # Tras un fallo grave rclone la aparta con «-err»: sirve si no hay otra
            orden = (not ruta.endswith("-err"), st.st_mtime_ns)
            if mejor is None or orden > mejor[0]:
                mejor = (orden, ruta, (ruta, st.st_mtime_ns, st.st_size, st.st_ino))
        return mejor[1:] if mejor else (None, None)

    def al_dia(self):
        """Relee la lista si hubo otra sincronización. Se llama antes de cada repaso.
        Devuelve las carpetas que tuvo que leer."""
        ruta, firma = self._buscar_lista()
        if firma == self.firma and self.pendientes is not None:
            return ()
        self.archivos, self.carpetas = {}, set()
        if ruta:
            try:
                self.archivos, self.carpetas = leer_lista_bisync(ruta)
            except OSError:
                firma = None
        self.firma = firma
        self.pendientes, self.con_pendientes = set(), Counter()
        return self._buscar_pendientes("")

    # ---------------------- lo que se está moviendo ----------------------
    def movimientos(self):
        """Lo que falta por subir, cuando la sincronización en curso empieza a copiar. Antes
        solo compara, y sin Internet no pasa de ahí: rclone deja la lista nueva de la nube
        («path2.lst-new») cuando ha terminado de leerla."""
        copiando = self.en_curso() and any(st.st_mtime >= self.desde - 1
                                           for _ruta, st in self._listas(r"path2\.lst-new"))
        if copiando == self.en_camino:
            return ()
        self.en_camino = copiando
        return tuple(self.pendientes or ())

    def espera(self, _reciente):
        return PREGUNTAR if self.en_curso() and not self.en_camino else None

    # ------------------------------ estado ------------------------------
    def _subido(self, rel, tam, mtime):
        previo = self.archivos.get(rel)
        return bool(previo and previo[0] == tam and abs(previo[1] - mtime) <= TOLERANCIA)

    def _falta(self):
        """Estado de lo que no está en la lista. Mientras se copia está en camino, tanto si es
        de aquí y se sube como si acaba de llegar de la nube. La lista solo cambia al terminar
        bien: si algo falla, vuelve a verse en local."""
        return SINCRONIZANDO if self.en_camino else LOCAL

    def archivo(self, rel, tam, mtime):
        return SINCRONIZADO if self._subido(rel, tam, mtime) else self._falta()

    def carpeta(self, rel, _listar_en):
        if self.con_pendientes[rel] or rel in self.pendientes:
            return self._falta()
        return None if self.en_curso() and rel not in self.carpetas else SINCRONIZADO

    # ----------------------- lo que falta por subir -----------------------
    def _apuntar(self, rel, pendiente):
        if (rel in self.pendientes) == pendiente:
            return
        (self.pendientes.add if pendiente else self.pendientes.discard)(rel)
        madre = os.path.dirname(rel)
        while madre:
            self.con_pendientes[madre] += 1 if pendiente else -1
            madre = os.path.dirname(madre)

    def _buscar_pendientes(self, rel):
        """Compara el disco con la lista, de esa carpeta hacia dentro."""
        por_ver, leidas = [rel], []
        while por_ver:
            carpeta = por_ver.pop()
            leidas.append(carpeta)
            try:
                with os.scandir(os.path.join(self.raiz, carpeta)) as contenido:
                    for e in contenido:
                        self._comparar(os.path.join(carpeta, e.name), e, por_ver)
            except OSError:
                continue
        return leidas

    def _comparar(self, rel, entrada, por_ver):
        try:
            if entrada.is_symlink() or nr.ignorar_archivo(rel):
                return                # rclone no los sube
            if entrada.is_dir():
                por_ver.append(rel)
                nueva = bool(self.carpetas) and rel not in self.carpetas
            elif entrada.is_file():
                st = entrada.stat()
                nueva = not self._subido(rel, st.st_size, int(st.st_mtime))
            else:
                return
        except OSError:
            return
        self._apuntar(rel, nueva)

    # ------------------------------ avisos ------------------------------
    def preparar(self, ino):
        pass

    def aviso(self, _wd, _mascara, _nombre):
        return None

    def cambiaron(self, rels):
        """La persona creó, cambió o borró esto."""
        leidas = []
        for rel in rels:
            if self.con_pendientes[rel]:              # era una carpeta con cosas por subir
                for p in [p for p in self.pendientes if p.startswith(rel + "/")]:
                    self._apuntar(p, False)
            self._apuntar(rel, False)
            ruta = os.path.join(self.raiz, rel)
            por_ver = []
            self._comparar(rel, _Entrada(ruta), por_ver)
            if por_ver:
                leidas += self._buscar_pendientes(rel)
        return leidas

    def descansar(self):
        """Ningún explorador muestra la carpeta: se suelta la memoria de la lista."""
        self.firma, self.pendientes, self.en_camino = None, None, False
        self.archivos, self.carpetas, self.con_pendientes = {}, set(), Counter()

    def candidatas(self):
        return []


class _Entrada:
    """Un archivo suelto con la misma forma que los de os.scandir."""

    def __init__(self, ruta):
        self.ruta = ruta

    def is_symlink(self):
        return os.path.islink(self.ruta)

    def is_dir(self):
        return os.path.isdir(self.ruta)

    def is_file(self):
        return os.path.isfile(self.ruta)

    def stat(self):
        return os.stat(self.ruta)


# ==========================================================================
#  Registro de carpetas marcadas
# ==========================================================================

class Registro:
    """Recuerda qué carpetas llevan íconos: para poder quitarlos todos algún día y para
    estar pendiente de ellas al volver a iniciar sesión."""

    def __init__(self):
        self.candado = threading.Lock()
        self.cambiado = False
        self.nubes = {}               # raíz -> {"nube", "montada", "carpetas"}
        try:
            with open(ARCHIVO_REGISTRO, encoding="utf-8") as f:
                for raiz, datos in json.load(f).items():
                    self.nubes[raiz] = {"nube": str(datos["nube"]), "montada": bool(datos["montada"]),
                                        "carpetas": OrderedDict.fromkeys(map(str, datos["carpetas"]))}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def anotar(self, raiz, nombre, montada, rel):
        with self.candado:
            datos = self.nubes.setdefault(raiz, {"carpetas": OrderedDict()})
            datos.update(nube=nombre, montada=montada)
            carpetas = datos["carpetas"]
            if next(reversed(carpetas), None) != rel:
                carpetas[rel] = None
                carpetas.move_to_end(rel)
                while len(carpetas) > MAX_REGISTRO:
                    carpetas.popitem(last=False)
                self.cambiado = True

    def carpetas(self, raiz):
        """Las que llevan íconos, primero las últimas que se abrieron."""
        with self.candado:
            return list(reversed((self.nubes.get(raiz) or {}).get("carpetas", ())))

    def lista(self):
        with self.candado:
            return [(raiz, d["nube"], d["montada"]) for raiz, d in self.nubes.items()]

    def olvidar(self, raiz):
        with self.candado:
            if self.nubes.pop(raiz, None):
                self.cambiado = True

    def guardar(self):
        with self.candado:
            if not self.cambiado:
                return
            self.cambiado = False
            datos = {raiz: dict(d, carpetas=list(d["carpetas"])) for raiz, d in self.nubes.items()}
        try:
            if datos:
                nr.asegurar_dir(nr.DIR_LOGS)
                nr.escribir_atomico(ARCHIVO_REGISTRO, json.dumps(datos, ensure_ascii=True),
                                    privado=True)
            elif os.path.exists(ARCHIVO_REGISTRO):
                os.unlink(ARCHIVO_REGISTRO)
        except OSError as e:
            print("Íconos: no se pudo guardar el registro:", e, file=sys.stderr)


# ==========================================================================
#  Canal con el complemento de Dolphin
# ==========================================================================

def complemento_dolphin():
    """Archivo del complemento de Dolphin si está instalado, o None."""
    import glob
    lugares = [d for d in os.environ.get("QT_PLUGIN_PATH", "").split(":") if d]
    lugares += ["/usr/lib*/qt6/plugins", "/usr/lib/*/qt6/plugins", "/usr/local/lib*/qt6/plugins",
                "/usr/local/lib/*/qt6/plugins"]
    for lugar in lugares:
        for archivo in glob.glob(os.path.join(lugar, "kf6", "overlayicon", "nubes_dolphin.so")):
            return archivo
    return None


def _codificar(ruta):
    return quote(ruta, errors="surrogateescape")


class Cliente:
    """Un Dolphin conectado. Lo que se le cuenta se junta y se envía de una vez."""

    def __init__(self, conexion):
        self.conexion = conexion
        self.recibido = b""
        self.por_enviar = []
        self.candado = threading.Lock()

    def decir(self, *palabras):
        with self.candado:
            self.por_enviar.append(" ".join(palabras) + "\n")

    def enviar(self):
        with self.candado:
            texto, self.por_enviar = "".join(self.por_enviar), []
            if texto and self.conexion:
                try:
                    self.conexion.sendall(texto.encode("ascii"))
                except OSError:               # se cerró, o lleva segundos sin contestar
                    self._colgar()

    def _colgar(self):
        try:
            self.conexion.shutdown(socket.SHUT_RDWR)    # el bucle principal lo dará de baja
        except OSError:
            pass


class Canal:
    """Conversación con el complemento de Dolphin: una orden por línea, con las rutas
    escritas como en las direcciones web (%20). Solo este usuario puede abrir el canal.

      Dolphin → carpeta RUTA         está mostrando esa carpeta
      Dolphin ← raiz RUTA            ahí hay una nube
      Dolphin ← sin RUTA             ya no la hay
      Dolphin ← estado ESTADO RUTA   cómo está un archivo (y otra vez cada vez que cambia)
      Dolphin ← olvida RUTA          ya no se atiende esa carpeta: si vuelve, que pregunte
    """

    def __init__(self, pedido, conectado):
        self.pedido, self.conectado = pedido, conectado
        self.clientes = []
        self.raices = set()
        self.ruta = os.path.join(nr.asegurar_dir(nr.DIR_EJEC), "iconos.sock")
        try:
            os.unlink(self.ruta)              # quedó de una sesión anterior
        except OSError:
            pass
        self.escucha = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.escucha.bind(self.ruta)
        os.chmod(self.ruta, 0o600)
        self.escucha.listen(8)
        self.escucha.setblocking(False)
        self.aviso = GLib.io_add_watch(self.escucha.fileno(), GLib.IO_IN, self._llega)

    def _llega(self, *_):
        try:
            conexion, _direccion = self.escucha.accept()
        except OSError:
            return True
        conexion.settimeout(3)
        cliente = Cliente(conexion)
        self.clientes.append(cliente)
        GLib.io_add_watch(conexion.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                          self._lee, cliente)
        for raiz in self.raices:
            cliente.decir("raiz", _codificar(raiz))
        cliente.enviar()
        self.conectado()
        return True

    def _lee(self, _fd, _condicion, cliente):
        try:
            datos = cliente.conexion.recv(65536)
        except OSError:
            datos = b""
        if not datos or len(cliente.recibido) > 1000000:
            self.clientes.remove(cliente)
            with cliente.candado:
                cliente.conexion.close()
                cliente.conexion = None
            return False
        *lineas, cliente.recibido = (cliente.recibido + datos).split(b"\n")
        for linea in lineas:
            orden, _, ruta = linea.decode("ascii", "replace").partition(" ")
            if orden == "carpeta" and ruta:
                self.pedido(cliente, unquote(ruta, errors="surrogateescape"))
        return True

    def raiz(self, raiz, hay):
        """Avisa de que una nube apareció o se fue."""
        (self.raices.add if hay else self.raices.discard)(raiz)
        for cliente in self.clientes:
            cliente.decir("raiz" if hay else "sin", _codificar(raiz))
            cliente.enviar()

    def cerrar(self):
        for raiz in list(self.raices):
            self.raiz(raiz, False)
        GLib.source_remove(self.aviso)
        self.escucha.close()
        try:
            os.unlink(self.ruta)
        except OSError:
            pass


class Suscripcion:
    """Una carpeta que muestra Dolphin."""

    def __init__(self):
        self.clientes = set()
        self.estados = {}                     # nombre -> lo último que se le contó


# ==========================================================================
#  Vigía: mantiene al día los íconos de una nube
# ==========================================================================

class Vigia(threading.Thread):
    """Un hilo por nube: si una se queda esperando a Internet, las demás siguen."""

    MASCARA = CAMBIOS | IN_OPEN | IN_MOVE_SELF

    def __init__(self, nombre, raiz, fuente, registro, mirones, con_gvfs=True):
        super().__init__(name="iconos-" + nombre, daemon=True)
        self.nombre, self.raiz, self.fuente = nombre, raiz, fuente
        self.registro, self.mirones, self.con_gvfs = registro, mirones, con_gvfs
        self.montada = isinstance(fuente, FuenteMontada)
        self.buzon = queue.Queue()
        self.candado = threading.Lock()
        self.oido, self.timbre = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
        self.terminar = False
        self.fallo = None
        self.ino = None
        self.dirs = {}                # vigilancia -> carpeta (relativa a la raíz)
        self.wds = OrderedDict()      # carpeta -> vigilancia
        self.temporales = set()       # vigiladas solo mientras se sabe si están en pantalla
        self.dudosas = OrderedDict()  # recién abiertas -> (cuándo mirar, intento)
        self.visibles = set()         # las muestra un explorador que lee gvfs
        self.suscritas = OrderedDict()    # las muestra Dolphin: carpeta -> Suscripcion
        self.por_marcar = OrderedDict()
        self.por_vigilar = []
        self.repasadas = {}           # carpeta -> cuándo se repasó entera
        self.cambiados = set()
        self.plazo_cambios = 0.0
        self.nuevos = OrderedDict()   # últimos archivos que llegaron a una carpeta vigilada
        self.todo = False
        self.pregunta = None          # cuándo volver a mirar qué se está subiendo o bajando
        self.seguir_hasta = 0.0

    # --------------- órdenes desde otros hilos (nunca esperan) ---------------
    def avisar(self, que, dato=None):
        with self.candado:
            if self.oido is None:
                return
            self.buzon.put((que, dato))
            try:
                os.write(self.timbre, b".")
            except BlockingIOError:
                pass                  # ya hay avisos sin leer

    def parar(self):
        self.terminar = True
        self.avisar("nada")

    # ------------------------------- bucle -------------------------------
    def run(self):
        try:
            self.ino = Inotify()
            self._arrancar()
            sondeo = select.poll()
            sondeo.register(self.ino.fd, select.POLLIN)
            sondeo.register(self.oido, select.POLLIN)
            while not self.terminar:
                sondeo.poll(self._espera())
                self._recoger()
                self._atender()
        except Exception as e:  # noqa: BLE001 - sin íconos, pero el resto sigue funcionando
            if not self.terminar:
                self.fallo = e
                print("Íconos de «%s»: %r" % (self.nombre, e), file=sys.stderr)
        finally:
            with self.candado:
                os.close(self.oido)
                os.close(self.timbre)
                self.oido = None
            if self.ino:
                self.ino.cerrar()

    def _arrancar(self):
        self._vigilar("")
        self.fuente.preparar(self.ino)
        if not self.con_gvfs:
            return                    # solo está Dolphin, que dice qué carpetas muestra
        # Las carpetas a las que se puede entrar directamente, sin pasar por las de encima
        # (el kernel solo avisa de lo que se vigila): marcadores, las últimas y las que
        # tienen algo descargado. De una en una y después de lo que ya esté en pantalla,
        # porque en una nube lenta cada una puede tardar.
        marcadas = self.registro.carpetas(self.raiz)
        candidatas = self._marcadores() + marcadas[:20 if self.montada else MAX_VIGILADAS // 2]
        self.por_vigilar = [c for c in OrderedDict.fromkeys(candidatas + self.fuente.candidatas())
                            if c][::-1]
        self._mirar([""])

    def _marcadores(self):
        rutas = []
        try:
            with open(nr.MARCADORES_GTK, encoding="utf-8", errors="replace") as f:
                for linea in f:
                    uri = linea.split(" ", 1)[0].strip()
                    if uri.startswith("file://"):
                        ruta = unquote(uri[7:])
                        if ruta.startswith(self.raiz + "/"):
                            rutas.append(ruta[len(self.raiz) + 1:].rstrip("/"))
        except OSError:
            pass
        return rutas

    def _espera(self):
        """Milisegundos hasta lo próximo que hay que hacer (None: hasta que avisen)."""
        if self.todo or self.por_marcar or self.por_vigilar:
            return 0
        plazos = [cuando for cuando, _ in self.dudosas.values()]
        if self.cambiados:
            plazos.append(self.plazo_cambios)
        if self.pregunta is not None:
            plazos.append(self.pregunta)
        if not plazos:
            return None
        return max(0, int((min(plazos) - time.monotonic()) * 1000) + 1)

    # ------------------------------- avisos -------------------------------
    def _recoger(self, propias=()):
        """Apunta lo que avisaron el kernel y los otros hilos. `propias` son las carpetas que
        acabamos de leer nosotros: el primer aviso de que se abrió cada una no cuenta."""
        try:
            os.read(self.oido, 4096)
        except BlockingIOError:
            pass
        while True:
            try:
                que, dato = self.buzon.get_nowait()
            except queue.Empty:
                break
            if que == "cambio" and (dato + "/").startswith(self.raiz + "/"):
                self._cambio(dato[len(self.raiz) + 1:])
            elif que == "anotado" and dato in self.nuevos:
                self._cambio(dato)
            elif que == "mostrar":
                self._suscribir(*dato)
            elif que == "empieza":
                self.fuente.desde = dato
                self._seguir()
            elif que == "todo":
                self.todo = True
        descontadas = set()
        for wd, mascara, nombre in self.ino.leer():
            if mascara & IN_Q_OVERFLOW:              # hubo tantos cambios que se perdieron avisos
                self.todo = True
                continue
            de_la_cache = self.fuente.aviso(wd, mascara, nombre)
            if de_la_cache is not None:
                for rel in de_la_cache:
                    self._cambio(rel)
                self._seguir()
                continue
            carpeta = self.dirs.get(wd)
            if carpeta is None:
                continue
            if mascara & (IN_UNMOUNT | IN_IGNORED):
                self._olvidar(carpeta)
                if not carpeta:                      # se desmontó la nube o se borró la carpeta
                    self.terminar = True
                    return
                continue
            rel = os.path.join(carpeta, nombre) if nombre else carpeta
            if mascara & IN_OPEN:
                if not mascara & IN_ISDIR:
                    continue
                if rel in propias and (wd, nombre) not in descontadas:
                    descontadas.add((wd, nombre))
                else:
                    self._abierta(rel)
                continue
            if mascara & IN_MOVE_SELF:
                self._soltar_rama(carpeta)
                continue
            if mascara & IN_ISDIR and mascara & (IN_MOVED_FROM | IN_DELETE):
                self._soltar_rama(rel)
            if mascara & (IN_CREATE | IN_MOVED_TO | IN_CLOSE_WRITE):
                self.nuevos[rel] = None
                self.nuevos.move_to_end(rel)
                if len(self.nuevos) > MAX_NUEVOS:
                    self.nuevos.popitem(last=False)
            self._cambio(rel)

    def _suscribir(self, rel, cliente):
        """Dolphin está mostrando esa carpeta."""
        if not self._vigilar(rel):
            return                                   # ya no está
        suscripcion = self.suscritas.setdefault(rel, Suscripcion())
        self.suscritas.move_to_end(rel)
        if cliente not in suscripcion.clientes:
            for nombre, estado in suscripcion.estados.items():
                self._decir(cliente, os.path.join(rel, nombre), estado)
            suscripcion.clientes.add(cliente)
        self.por_marcar[rel] = None
        self.por_marcar.move_to_end(rel)
        if len(self.suscritas) > MAX_DOLPHIN:
            # No avisa cuando deja una carpeta: se sueltan las más viejas que no esté mostrando
            vistas = self._a_la_vista(self.suscritas) | {rel}
            for vieja in [c for c in self.suscritas if c not in vistas][:MAX_DOLPHIN // 2]:
                self._soltar(vieja)

    def _abierta(self, rel):
        """Alguien abrió esa carpeta: se mira enseguida si es un explorador."""
        if not self.con_gvfs and rel not in self.suscritas:
            return
        if rel not in self.wds:
            if not self._vigilar(rel):
                return
            self.temporales.add(rel)
        espera = max(time.monotonic() + PAUSAS[0], self.repasadas.get(rel, -REPETIR) + REPETIR)
        self.dudosas[rel] = (espera, 0)
        self.dudosas.move_to_end(rel)
        while len(self.dudosas) > MAX_DUDOSAS:
            vieja, _ = self.dudosas.popitem(last=False)
            if vieja in self.temporales:
                self._soltar(vieja)

    def _seguir(self):
        """Quizá algo empiece a subir o a bajar: se mira enseguida y durante un rato."""
        ahora = time.monotonic()
        self.seguir_hasta = ahora + SEGUIR
        pronto = ahora + PREGUNTAR / 4
        self.pregunta = min(self.pregunta or pronto, pronto)

    def _preguntar(self):
        if not self._mostradas():
            self.pregunta = None
            self.fuente.descansar()
            return
        for rel in self.fuente.movimientos():
            self._cambio(rel)
        ahora = time.monotonic()
        espera = self.fuente.espera(ahora < self.seguir_hasta)
        self.pregunta = None if espera is None else ahora + espera

    def _cambio(self, rel):
        if not self.cambiados:
            self.plazo_cambios = time.monotonic() + AGRUPAR
        self.cambiados.add(rel)

    # ----------------------- carpetas que se vigilan -----------------------
    def _ruta(self, rel):
        return os.path.join(self.raiz, rel) if rel else self.raiz

    def _vigilar(self, rel):
        wd = self.ino.vigilar(self._ruta(rel), self.MASCARA)
        if wd is None:
            if not rel:
                raise OSError("no se puede vigilar " + self.raiz)
            return False
        anterior = self.dirs.get(wd)
        if anterior is not None and anterior != rel:
            self.wds.pop(anterior, None)             # la misma carpeta con otro nombre
        self.dirs[wd] = rel
        self.wds[rel] = wd
        self.wds.move_to_end(rel)
        if len(self.wds) > MAX_VIGILADAS:
            for vieja in self.wds:
                if vieja and vieja not in self._mostradas() and vieja not in self.dudosas:
                    self._soltar(vieja)
                    break
        return True

    def _olvidar(self, rel):
        self.dirs.pop(self.wds.pop(rel, None), None)
        for donde in (self.visibles, self.temporales):
            donde.discard(rel)
        for donde in (self.dudosas, self.por_marcar, self.repasadas):
            donde.pop(rel, None)
        suscripcion = self.suscritas.pop(rel, None)
        if suscripcion:
            for cliente in suscripcion.clientes:
                cliente.decir("olvida", _codificar(self._ruta(rel)))
                cliente.enviar()

    def _soltar(self, rel):
        wd = self.wds.get(rel)
        self._olvidar(rel)
        if wd is not None:
            self.ino.soltar(wd)

    def _soltar_rama(self, rel):
        """La carpeta cambió de nombre o se borró: lo apuntado de ella ya no vale."""
        for otra in [c for c in self.wds if c == rel or c.startswith(rel + "/")]:
            self._soltar(otra)

    def _a_la_vista(self, carpetas, a_fondo=True):
        """Cuáles de esas carpetas está mostrando un explorador."""
        claves = self.ino.claves()
        de_quien = {claves[self.wds[c]]: c for c in carpetas if self.wds.get(c) in claves}
        return {de_quien[k] for k in self.mirones.ven(set(de_quien), a_fondo)}

    def _mirar(self, carpetas):
        """Decide si las carpetas recién abiertas están en pantalla."""
        vistas = self._a_la_vista(carpetas) if self.con_gvfs else set()
        for rel in carpetas:
            _, intento = self.dudosas.pop(rel, (0, len(PAUSAS)))
            if rel in vistas or rel in self.suscritas:
                self.temporales.discard(rel)
                if rel in vistas:
                    self.visibles.add(rel)
                self.por_marcar[rel] = None
                self.por_marcar.move_to_end(rel)
            elif intento + 1 < len(PAUSAS):
                self.dudosas[rel] = (time.monotonic() + PAUSAS[intento + 1], intento + 1)
            elif rel in self.temporales:
                self._soltar(rel)

    # ------------------------------ íconos ------------------------------
    def _atender(self):
        if self.terminar:
            return
        ahora = time.monotonic()
        if self.todo:                                # terminó una sincronización
            self.todo = False
            self.fuente.descansar()
            self._cerradas()
            for rel in self._mostradas():
                self.por_marcar.setdefault(rel)
        vencidas = [rel for rel, (cuando, _) in self.dudosas.items() if cuando <= ahora]
        if vencidas:
            self._mirar(vencidas)
        if self.pregunta is not None and ahora >= self.pregunta:
            self._preguntar()
        if self.cambiados and ahora >= self.plazo_cambios:
            self._marcar_cambiados()
        elif self.por_marcar:
            self._marcar_carpeta(self.por_marcar.popitem()[0])    # la última abierta, primero
        elif self.por_vigilar:
            self._vigilar(self.por_vigilar.pop())
            if not self.por_vigilar:
                self._mirar([c for c in self.wds if c not in self.visibles])
        self._enviar()

    def _mostradas(self):
        return self.visibles | self.suscritas.keys()

    def _cerradas(self):
        """Deja de atender las carpetas que ya no se ven."""
        if self.visibles:
            self.visibles &= self._a_la_vista(self.visibles, a_fondo=False)
        for rel, suscripcion in list(self.suscritas.items()):
            suscripcion.clientes = {c for c in suscripcion.clientes if c.conexion}
            if not suscripcion.clientes:
                del self.suscritas[rel]
        if not self._mostradas():
            self.fuente.descansar()

    def _listar(self, rel):
        self._recoger()
        lista = listar(self.raiz, rel)
        self._recoger(propias=(rel,))
        return lista

    def _al_dia(self, cambiados=()):
        """Pone al día lo que se sabe de la nube."""
        self._recoger()
        leidas = set(self.fuente.al_dia())
        leidas.update(self.fuente.cambiaron(cambiados))
        self._recoger(propias=leidas)

    def _marcar_carpeta(self, rel):
        try:
            lista = self._listar(rel)
        except GLib.Error as e:
            if not rel:
                raise OSError(e.message) from None
            self._soltar(rel)                        # ya no está
            return
        self._al_dia()
        puestos = 0
        for archivo in lista:
            if self._marcar(archivo):
                puestos += 1
                if puestos % 50 == 0:
                    self._enviar()
                    self._recoger()
                    if self.terminar:
                        return
                    if any(c <= time.monotonic() for c, _ in self.dudosas.values()):
                        self.por_marcar[rel] = None  # abrieron otra carpeta: esta sigue después
                        self.por_marcar.move_to_end(rel, last=False)
                        return
        self.repasadas[rel] = time.monotonic()
        self._seguir()                               # quizá ya se estaba subiendo algo
        if self.con_gvfs:
            self.registro.anotar(self.raiz, self.nombre, self.montada, rel)

    def _marcar_cambiados(self):
        cambiados, self.cambiados = self.cambiados, set()
        self._cerradas()
        mostradas = self._mostradas()
        if not mostradas:
            return
        self._al_dia(cambiados)
        por_carpeta = {}
        for rel in cambiados:
            while rel:                               # el archivo y las carpetas que lo contienen
                madre = os.path.dirname(rel)
                if madre in mostradas:
                    por_carpeta.setdefault(madre, set()).add(rel)
                rel = madre
        for madre, hijos in por_carpeta.items():
            if len(hijos) > 30:
                self.por_marcar[madre] = None        # sale más barato repasarla entera
                continue
            for rel in sorted(hijos):
                archivo = consultar(self.raiz, rel)
                if archivo:
                    self._marcar(archivo)
                elif madre in self.suscritas:        # se borró
                    self.suscritas[madre].estados.pop(os.path.basename(rel), None)

    def estado(self, archivo):
        """Estado de un archivo o carpeta; None si ahora mismo no se sabe."""
        if archivo.carpeta:
            return self.fuente.carpeta(archivo.rel, self._listar)
        return self.fuente.archivo(archivo.rel, archivo.tam, archivo.mtime)

    def _marcar(self, archivo):
        """Pone el ícono que toca. True si hubo que cambiarlo."""
        if nr.ignorar_archivo(archivo.rel):          # temporal de un programa: sin ícono
            quitar(self.raiz, archivo)
            return False
        estado = self.estado(archivo)
        if estado is None:
            return False
        contado = self._contar(archivo.rel, estado)
        if not self.con_gvfs:
            return contado
        emblemas = [EMBLEMAS[estado]] + [e for e in archivo.emblemas if e not in NUESTROS]
        if emblemas == archivo.emblemas:
            return False
        try:
            anotar(self.raiz, archivo, emblemas)
        except GLib.Error as e:
            if os.path.lexists(os.path.join(self.raiz, archivo.rel)):
                raise OSError("no se pudo anotar el ícono: " + e.message) from None
            return False                             # lo borraron mientras tanto
        return True

    # ------------------------------ Dolphin ------------------------------
    def _contar(self, rel, estado):
        """Le cuenta el estado a los Dolphin que muestran la carpeta, si cambió."""
        carpeta, nombre = os.path.split(rel)
        suscripcion = self.suscritas.get(carpeta)
        if not suscripcion or suscripcion.estados.get(nombre) == estado:
            return False
        suscripcion.estados[nombre] = estado
        for cliente in suscripcion.clientes:
            self._decir(cliente, rel, estado)
        return True

    def _decir(self, cliente, rel, estado):
        cliente.decir("estado", estado, _codificar(self._ruta(rel)))

    def _enviar(self):
        for cliente in {c for s in self.suscritas.values() for c in s.clientes}:
            cliente.enviar()


# ==========================================================================
#  Conjunto: lo que usa el icono del área de notificaciones
# ==========================================================================

class Iconos:
    """Un vigía por cada nube montada o sincronizada, y limpieza de lo que ya no toca."""

    def __init__(self, bus, en_curso, al_conectar):
        self.en_curso = en_curso      # en_curso(nombre): ¿se está sincronizando ahora?
        self.con_gvfs = disponible()
        self.dolphin = bool(complemento_dolphin())
        self.registro = Registro()
        self.mirones = Mirones()
        self.vigias = {}              # raíz -> Vigia
        self.parados = {}             # raíz -> el último que se detuvo (quizá esté terminando)
        self.fallos = {}              # raíz -> (cuántos seguidos, cuándo volver a intentarlo)
        self.sincronizando = set()
        self.limpiando = set()
        self.copias = queue.Queue()
        instalar_iconos()
        try:
            self.canal = Canal(self._mostrar, al_conectar)
        except OSError as e:
            self.canal = None
            print("Íconos: sin canal para Dolphin:", e, file=sys.stderr)
        if self.con_gvfs:
            # Al copiar un archivo, algunos exploradores copian también sus emblemas: una copia
            # hecha fuera de la nube no debe llevar el ícono
            bus.signal_subscribe(None, "org.gtk.vfs.Metadata", "AttributeChanged",
                                 "/org/gtk/vfs/metadata", None, Gio.DBusSignalFlags.NONE,
                                 self._anotado)
            threading.Thread(target=self._limpiar_copias, daemon=True).start()

    def sirven(self):
        """True si en este equipo hay algún explorador que pueda mostrarlos."""
        return self.con_gvfs or self.dolphin or bool(self.canal and self.canal.clientes)

    def _mostrar(self, cliente, ruta):
        """Un Dolphin está mostrando esa carpeta."""
        ruta = os.path.normpath(ruta)
        for raiz, vigia in self.vigias.items():
            if (ruta + "/").startswith(raiz + "/"):
                vigia.avisar("mostrar", (ruta[len(raiz) + 1:], cliente))
                return

    def actualizar(self, montadas, sincronizadas, conexiones, activo=True):
        """Se llama cada pocos segundos con {carpeta: nombre} de lo que hay ahora."""
        actuales = dict(montadas)
        actuales.update(sincronizadas)
        trabajar = activo and (self.con_gvfs or bool(self.canal and self.canal.clientes))
        reloj = time.monotonic()
        for raiz, vigia in list(self.vigias.items()):
            if vigia.is_alive() and trabajar and raiz in actuales:
                continue
            vigia.parar()
            self.parados[raiz] = self.vigias.pop(raiz)
            if self.canal:
                self.canal.raiz(raiz, False)
            if vigia.fallo:                          # cada vez se espera más antes de insistir
                veces = self.fallos.get(raiz, (0, 0))[0] + 1
                self.fallos[raiz] = (veces, reloj + min(10 * 3 ** veces, 1800))
        if trabajar:
            for raiz, nombre in actuales.items():
                if (raiz in self.vigias or raiz in self.limpiando
                        or self.fallos.get(raiz, (0, 0))[1] > reloj
                        or (raiz in sincronizadas and not os.path.isdir(raiz))):
                    continue
                fuente = (FuenteMontada(nombre) if raiz in montadas else
                          FuenteSincronizada(nombre, raiz, lambda n=nombre: self.en_curso(n)))
                self.vigias[raiz] = Vigia(nombre, raiz, fuente, self.registro, self.mirones,
                                          self.con_gvfs)
                self.vigias[raiz].start()
                if self.canal:
                    self.canal.raiz(raiz, True)
        for raiz in set(self.fallos) - set(actuales):
            del self.fallos[raiz]                    # al volver a montarla se intenta de nuevo
        # Al empezar y al terminar una sincronización cambia el estado de muchos archivos
        ahora = {raiz for raiz, nombre in sincronizadas.items() if self.en_curso(nombre)}
        for raiz in self.sincronizando ^ ahora:
            if raiz in self.vigias:
                self.vigias[raiz].avisar("empieza" if raiz in ahora else "todo", time.time())
        self.sincronizando = ahora
        self._limpiar_viejas(montadas, sincronizadas, conexiones, activo)
        self.registro.guardar()

    def cambio(self, raiz, *rutas):
        """Cambió algo dentro de una carpeta sincronizada (lo avisa su vigilancia)."""
        vigia = self.vigias.get(raiz)
        if vigia:
            for ruta in rutas:
                vigia.avisar("cambio", ruta)

    # ------------------------------ limpieza ------------------------------
    def _limpiar_viejas(self, montadas, sincronizadas, conexiones, activo):
        """Quita los íconos de lo que ya no se atiende: opción apagada, nube eliminada,
        sincronización desactivada o carpeta cambiada de sitio."""
        for raiz, nombre, montada in self.registro.lista():
            if raiz in self.limpiando or (activo and (raiz in montadas or raiz in sincronizadas)):
                continue
            if montada and raiz not in montadas:
                if nombre in conexiones and raiz == nr.punto_montaje(nombre):
                    continue                         # solo está desmontada: se deja para después
                tarea = borrar_rastro
            else:
                tarea = self._quitar_todos
            self.limpiando.add(raiz)
            threading.Thread(target=self._limpiar, args=(tarea, raiz), daemon=True).start()

    def _limpiar(self, tarea, raiz):
        vigia = self.parados.pop(raiz, None)
        if vigia:
            vigia.join(10)                           # que no ponga uno después de quitarlos
        try:
            tarea(raiz)
        finally:
            self.registro.olvidar(raiz)
            self.limpiando.discard(raiz)

    def _quitar_todos(self, raiz, limite=None):
        for rel in self.registro.carpetas(raiz):
            if limite and time.monotonic() > limite:
                return
            try:
                lista = listar(raiz, rel)
            except GLib.Error:
                continue                             # ya no existe
            for archivo in lista:
                quitar(raiz, archivo)

    def cerrar(self, quitar_iconos, espera=8):
        """Detiene todo. Al cerrar el programa a propósito también quita los íconos: sin él
        nadie los pondría al día y podrían decir algo que ya no es cierto."""
        for vigia in self.vigias.values():
            vigia.parar()
        if self.canal:
            self.canal.cerrar()
        if quitar_iconos:
            limite = time.monotonic() + espera
            montajes = nr.montajes_actuales()

            def trabajo():
                for vigia in self.vigias.values():
                    vigia.join(max(0, limite - time.monotonic()))
                for raiz, _nombre, montada in self.registro.lista():
                    if raiz in montajes or not montada:
                        self._quitar_todos(raiz, limite)
            hilo = threading.Thread(target=trabajo, daemon=True)
            hilo.start()
            hilo.join(espera + 1)
        self.registro.guardar()

    # ---------------------- copias fuera de la nube ----------------------
    def _anotado(self, _bus, _remitente, _ruta, _iface, _senal, parametros, *_):
        self.copias.put(parametros.unpack())

    def _limpiar_copias(self):
        while True:
            anotados = {self.copias.get()}
            time.sleep(0.2)                          # suelen llegar muchos juntos
            while not self.copias.empty():
                anotados.add(self.copias.get())
            raices = set(self.vigias) | {raiz for raiz, _nombre, _montada in self.registro.lista()}
            reales = [(os.path.realpath(raiz) + "/", raiz) for raiz in raices]
            for arbol, ruta in anotados:
                ruta = resolver_gvfs(arbol, ruta)
                if not ruta:
                    continue
                for real, raiz in reales:
                    if ruta.startswith(real):
                        # Copiado dentro de la nube: hay que ponerle el ícono que le toca
                        vigia = self.vigias.get(raiz)
                        if vigia:
                            vigia.avisar("anotado", ruta[len(real):])
                        break
                else:
                    archivo = consultar(os.path.dirname(ruta), os.path.basename(ruta))
                    if archivo:
                        quitar(os.path.dirname(ruta), archivo)


def resolver_gvfs(arbol, ruta):
    """Ruta real de un archivo anotado en gvfs. «arbol» dice a partir de dónde se cuenta:
    home (carpeta personal), root (todo el sistema) o uuid-X / label-X (un disco)."""
    arbol = os.path.basename(arbol)
    ruta = "/" + ruta.lstrip("/")
    if arbol == "root":
        return ruta
    if arbol == "home":
        return os.path.realpath(nr.HOME) + ruta
    clase, _, valor = arbol.partition("-")
    disco = os.path.realpath("/dev/disk/by-%s/%s" % (clase, valor))
    try:
        with open("/proc/mounts", encoding="utf-8", errors="surrogateescape") as f:
            for linea in f:
                partes = linea.split()
                if os.path.realpath(nr._decodificar_mounts(partes[0])) == disco:
                    return nr._decodificar_mounts(partes[1]).rstrip("/") + ruta
    except (OSError, IndexError):
        pass
    return None


# ==========================================================================
#  Quitarlo todo (desinstalar, equipo compartido)
# ==========================================================================

def quitar_todo():
    """Quita los íconos de todos los archivos. Se usa al desinstalar, con el icono cerrado."""
    if not disponible():
        return 0
    registro = Registro()
    montajes = nr.montajes_actuales()
    for raiz, _nombre, montada in registro.lista():
        if montada and raiz not in montajes:
            borrar_rastro(raiz)
        else:
            for rel in registro.carpetas(raiz):
                try:
                    for archivo in listar(raiz, rel):
                        quitar(raiz, archivo)
                except GLib.Error:
                    continue
        registro.olvidar(raiz)
    registro.guardar()
    return 0


def olvidar_nubes(carpetas):
    """Modo «equipo compartido»: que no queden en gvfs los nombres de los archivos de la
    persona anterior. Se llama con las nubes ya desmontadas."""
    quitar_todo()
    for raiz in carpetas:
        borrar_rastro(raiz)


if __name__ == "__main__":
    if "--quitar" in sys.argv[1:]:
        sys.exit(quitar_todo())
    print(__doc__)
