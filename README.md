# Lázaro Nubes

Interfaz gráfica sencilla, en español, para usar **rclone** en Linux y conectar
**Google Drive**, **Microsoft OneDrive** y **Dropbox** como carpetas normales
dentro del explorador de archivos.

- Asistente paso a paso con mensajes explicativos (y ayudas al pasar el ratón).
- Inicio de sesión en la web oficial de cada servicio: la aplicación nunca ve tu contraseña.
- Monta cada nube en `~/Nubes/<nombre>` y la añade a la barra lateral de
  Nautilus, Nemo, Caja, Thunar, PCManFM y Dolphin, y a los diálogos «Abrir/Guardar».
- **Sincronización con una carpeta local** (`rclone bisync`): copia completa que
  funciona sin Internet, en `~/NubesSincronizadas/<nombre>`.
- **Icono en el área de notificaciones** que muestra si está sincronizando, si todo
  está al día, si hay errores o si está en pausa; avisa cuando llegan archivos
  nuevos y su menú permite abrir la carpeta local o la nube en el navegador,
  sincronizar ahora, pausar y ver los archivos añadidos recientemente.
- **Íconos de estado sobre cada archivo** en el explorador: sincronizado, en la nube o
  solo en este equipo ([cómo se ven](#íconos-de-estado-en-el-explorador-de-archivos)).
- Montaje automático al iniciar sesión (autoarranque XDG, sin systemd: funciona con OpenRC, runit, etc.).
- Muestra el espacio usado/libre de cada cuenta.
- Toma los colores (claro u oscuro) y la letra del escritorio, si GTK 3 está disponible.
- Solo usa Python 3 + Tkinter para la ventana y PyGObject (Gio) para el icono,
  así que funciona en cualquier distribución: Debian/Ubuntu/Mint, Fedora,
  Arch/Manjaro, openSUSE, Void, Solus, Gentoo y **Alpine Linux** (BusyBox/musl).

## Instalación

```bash
chmod +x instalar.sh
```

```bash
./instalar.sh
```

El instalador detecta tu gestor de paquetes (`apk`, `apt`, `dnf`, `yum`,
`pacman`, `zypper`, `xbps`, `eopkg`, `emerge`), instala `rclone`, `fuse3`,
`python3-tk`, PyGObject y `xdg-utils` (pidiendo permisos con `sudo`, `doas` o `su`),
crea el lanzador **Lázaro Nubes** en el menú de aplicaciones y deja en marcha el
icono del área de notificaciones (que también se iniciará solo en cada sesión).

En Alpine además carga el módulo `fuse` y lo añade a `/etc/modules`.

Ejecútalo con tu usuario normal, **no con sudo**: pedirá la contraseña solo cuando
la necesite. Si tu distribución no trae rclone, o trae una versión anterior a la
1.66, ofrece descargar el binario oficial y **verifica su suma SHA-256** antes de
instalarlo.

Si usas **Dolphin** (KDE Plasma 6), añade su complemento para ver los íconos de estado
sobre los archivos. Se compila en tu equipo, así que también instala las herramientas
que hacen falta para eso:

```bash
./instalar.sh --dolphin
```

En **Lázaro Linux** no hace falta: desde la versión 0.3, el complemento llega con las
actualizaciones del sistema.

Para computadores de aula donde varias personas usan la misma cuenta:

```bash
./instalar.sh --equipo-compartido
```

Si ya tienes las dependencias, o no tienes permisos de administrador:

```bash
./instalar.sh --sin-dependencias
```

Para desinstalar (no borra tus conexiones, tus carpetas sincronizadas ni tus archivos en la nube):

```bash
./instalar.sh --desinstalar
```

También puedes ejecutarla sin instalar: `python3 nubes_rclone.py`

## Uso

1. **Requisitos**: comprueba que tienes todo; si falta algo te muestra la orden exacta para tu distribución.
2. **Conectar una nube**: elige el servicio, pon un nombre, elige si quieres
   *montarla* o *sincronizarla con una carpeta local* y pulsa *Conectar*.
   Se abre el navegador, inicias sesión, aceptas y listo.
3. **Mis nubes**: monta, desmonta, abre en el explorador, configura la
   sincronización, sincroniza ahora, consulta el espacio, **renueva la sesión**
   («Reconectar sesión», sin borrar la conexión), limita la **velocidad máxima**
   (también desde el menú del icono) o elimina la conexión.

### Montar o sincronizar

| | Montar | Sincronizar |
|---|---|---|
| Espacio en disco | Casi nada (caché) | Lo mismo que tu nube |
| Sin Internet | Solo lo abierto hace poco | Todo |
| Cambios locales | Se suben al guardar | Se suben ~15 s después |
| Cambios en la nube | Aparecen en ~1 min | Cada 2–60 min (configurable) |

### Icono del área de notificaciones

| Icono | Significado |
|---|---|
| Nube con ✔ | Todo al día |
| Nube con flechas | Sincronizando |
| Nube con punto naranja | Llegaron archivos nuevos (se quita al abrir el menú) |
| Nube gris con pausa | Sincronización en pausa |
| Nube con ⚠ roja | Error (el menú explica qué pasó y ofrece «Reparar») |

Clic izquierdo: abre la ventana (otro clic la cierra). Clic derecho: menú. Clic central: sincronizar todo.

Funciona en KDE Plasma, XFCE, Cinnamon, MATE, LXQt, Budgie, Waybar y otros
paneles compatibles con StatusNotifierItem; en bandejas X11 antiguas usa GTK
como respaldo. **En GNOME** hace falta la extensión *AppIndicator and
KStatusNotifierItem Support* (Ubuntu ya la incluye).

Desde la terminal:

```bash
nubes-rclone --montar-auto
```

```bash
nubes-rclone --desmontar-todo
```

```bash
nubes-rclone --bandeja
```

```bash
nubes-rclone --quitar-iconos
```

(esta última quita los íconos de estado de todos los archivos; no hace falta para
desinstalar, que ya lo hace)

Sin PyGObject (sistemas mínimos o gestores de ventanas sin bandeja) la
sincronización funciona igual, sin icono. También se puede pedir expresamente:

```bash
nubes-rclone --sincronizar-servicio
```

### Íconos de estado en el explorador de archivos

Cada archivo y cada carpeta de tus nubes lleva encima un ícono que dice dónde está:

| Ícono | Archivo | Carpeta |
|---|---|---|
| <img src="imagenes/estado-sincronizado.svg" width="24" alt="Visto bueno verde"> **Sincronizado** | Está en este equipo y en la nube, iguales | Todo lo de dentro está sincronizado |
| <img src="imagenes/estado-sincronizando.svg" width="24" alt="Flechas moradas"> **Sincronizando** | Se está subiendo o descargando en este momento | Dentro se está moviendo algo |
| <img src="imagenes/estado-nube.svg" width="24" alt="Nube azul"> **En la nube** | Se descarga cuando lo abres: hace falta Internet | Dentro hay algo sin descargar |
| <img src="imagenes/estado-local.svg" width="24" alt="Computador naranja"> **En local** | Solo está en este equipo: todavía no se ha subido | Dentro hay algo sin subir |

<img src="imagenes/iconos-thunar.png" width="49%" alt="Thunar con los tres íconos de estado"> <img src="imagenes/iconos-dolphin.png" width="49%" alt="Dolphin con los cuatro íconos de estado">

- Los íconos cambian solos. Un archivo que guardas en una nube montada se ve naranja unos
  segundos, después con flechas mientras se sube, y al final verde. Si te quedas sin
  Internet, sigue en naranja. **Mientras veas el naranja o las flechas, no apagues el
  equipo ni desmontes la nube.**
- Al abrir un archivo de la nube verás las flechas mientras se descarga y el verde cuando
  ya está completo. Los que tardan menos de un segundo pasan directamente a verde.
- En una carpeta sincronizada, lo que falta por subir está en naranja hasta que la
  siguiente sincronización empieza a copiar, y entonces lleva flechas hasta que termina.
  Lo que llega de la nube también lleva flechas mientras tanto.
- En las nubes montadas, un archivo verde vuelve a la nube azul cuando se borra su copia
  temporal (24 horas sin usarlo). En las carpetas sincronizadas no hay nube azul: todo
  está en el equipo.
- Funcionan en **Thunar, Nautilus, Nemo, Caja, PCManFM y PCManFM-Qt**, que necesitan
  `gvfs` (lo instala `instalar.sh` si falta), y en **Dolphin** de Plasma 6 con su
  complemento (`./instalar.sh --dolphin`). En Dolphin y en los demás se apagan igual: menú
  del icono de nube → «Íconos en los archivos».
- Los pone el icono del área de notificaciones. Si lo cierras, también se quitan los
  íconos de los archivos, para que no digan algo que ya no es cierto.
- No cambian tus archivos ni suben nada: son una anotación en tu equipo (gvfs), y solo se
  atienden las carpetas que tienes a la vista.

### Equipos compartidos

Con el modo «equipo compartido» (botón en «Mis nubes» o `--equipo-compartido` al
instalar), cada inicio de sesión desconecta y olvida todas las nubes y borra la
caché (también los registros y las listas de archivos de la sincronización),
para que la siguiente persona no acceda a las cuentas de la anterior. Se
hace **una sola vez por sesión**: si el icono se reinicia a mitad de clase no se
borra lo que el docente acaba de conectar. Al terminar, el menú del icono ofrece
«Desconectar todas las cuentas»: si algún programa retiene archivos abiertos,
cierra igualmente el proceso de rclone y avisa en rojo si algo no se pudo
desconectar. En este modo no se permite sincronizar con carpeta local ni montar
automáticamente. Lo más seguro sigue siendo un usuario de Linux por persona.

**Importante:** desconectar las nubes no cierra la sesión de Google o Microsoft
en el navegador. En un aula, ciérrala también en Firefox/Chrome o usa una
ventana privada para iniciar sesión.

### Seguridad

- Ajustes en `~/.config/nubes-rclone` con permisos `0700`/`0600`.
- Sockets de control, bloqueos y peticiones en `$XDG_RUNTIME_DIR/nubes-rclone` (privado).
- El `client_secret` propio no aparece en la lista de procesos durante el inicio de
  sesión (se pasa por el entorno); al terminar se escribe directamente en `rclone.conf`
  (permisos `0600`). Solo si esa configuración está cifrada se guarda con una orden de
  rclone, que dura unos milisegundos.
- La caché de archivos abiertos se limita a 2 GB (`cache_max` en `ajustes.json`).

## Archivos

| Qué | Dónde |
|---|---|
| Conexiones de rclone (tokens) | `~/.config/rclone/rclone.conf` |
| Ajustes de la aplicación | `~/.config/nubes-rclone/ajustes.json` |
| Inicio automático | `~/.config/autostart/nubes-rclone-automontaje.desktop` y `nubes-rclone-bandeja.desktop` |
| Registros | `~/.cache/nubes-rclone/<nombre>.log` y `<nombre>-sincronizacion.log` |
| Estado de la sincronización | `~/.cache/nubes-rclone/estado.json` |
| Carpetas con íconos de estado | `~/.cache/nubes-rclone/iconos.json` |
| Dibujos de los íconos de estado | `~/.local/share/icons/hicolor/scalable/emblems/emblem-nubes-*.svg` |
| Complemento de Dolphin | `/usr/lib/qt6/plugins/kf6/overlayicon/nubes_dolphin.so` (la carpeta cambia según la distribución) |
| Sockets, bloqueos y peticiones | `$XDG_RUNTIME_DIR/nubes-rclone/` |
| Marcadores GTK / KDE | `~/.config/gtk-3.0/bookmarks`, `~/.local/share/user-places.xbel` |

## Notas

- Se monta con `--vfs-cache-mode full`, así cualquier programa puede abrir y
  editar archivos; los cambios se suben en segundo plano. Espera a que terminen
  antes de desmontar o apagar.
- Si Dolphin está abierto mientras se añade el marcador, puede que tengas que
  reiniciarlo para verlo.
- La sincronización usa `rclone bisync`: la primera vez une ambas copias sin
  borrar nada; después, lo que borres en un lado se borra en el otro. Si un
  archivo cambió en ambos lados se conserva el más reciente y el otro se
  renombra. rclone se detiene por seguridad si fuera a borrar más de la mitad
  de los archivos.
- Las funciones de recuperación automática de bisync necesitan rclone 1.66 o
  posterior; con versiones anteriores la sincronización funciona igual, pero
  con menos protección ante cortes.
