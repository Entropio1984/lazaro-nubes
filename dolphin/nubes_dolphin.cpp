/*
 * Íconos de estado de Lázaro Nubes en Dolphin (KDE Plasma 6).
 *
 * Dolphin no lee los emblemas de gvfs que usan los demás exploradores: hay que darle los
 * íconos con un complemento. Este no averigua nada: le pregunta al icono de Lázaro Nubes
 * (nubes_iconos.py) por un canal local y recuerda lo que le contesta. Si Lázaro Nubes no está
 * en marcha, Dolphin se ve como siempre.
 *
 * Lo que se dicen, una orden por línea y con las rutas como en las direcciones web (%20):
 *   → carpeta RUTA         Dolphin está mostrando esa carpeta
 *   ← raiz RUTA            ahí hay una nube
 *   ← sin RUTA             ya no la hay
 *   ← estado ESTADO RUTA   cómo está un archivo
 *   ← olvida RUTA          ya no atiende esa carpeta: si se vuelve a abrir, hay que preguntar
 */

#include <KOverlayIconPlugin>

#include <QElapsedTimer>
#include <QFileInfo>
#include <QHash>
#include <QLocalSocket>
#include <QStandardPaths>
#include <QTimer>
#include <QUrl>

#include <algorithm>

class NubesDolphin : public KOverlayIconPlugin
{
    Q_OBJECT
    Q_PLUGIN_METADATA(IID "org.kde.overlayicon.nubes" FILE "nubes_dolphin.json")

public:
    explicit NubesDolphin(QObject *padre = nullptr)
        : KOverlayIconPlugin(padre)
    {
        connect(&m_canal, &QLocalSocket::connected, this, [this] {
            m_reintento.stop();
        });
        connect(&m_canal, &QLocalSocket::readyRead, this, &NubesDolphin::leer);
        connect(&m_canal, &QLocalSocket::disconnected, this, &NubesDolphin::seFue);
        m_reintento.setInterval(10000);
        connect(&m_reintento, &QTimer::timeout, this, &NubesDolphin::conectar);
        m_reintento.start();
        conectar();
    }

    ~NubesDolphin() override
    {
        // Al destruirse, el canal avisa de que se cerró, y para entonces ya no existe lo demás
        m_canal.disconnect(this);
    }

    // Dolphin la llama por cada archivo que pinta y no puede esperar: se contesta con lo que
    // ya se sabe, y lo demás llega después con overlaysChanged.
    QStringList getOverlays(const QUrl &url) override
    {
        if (!url.isLocalFile()) {
            return {};
        }
        const QString ruta = url.toLocalFile();
        const int corte = ruta.lastIndexOf(QLatin1Char('/'));
        if (corte < 1) {
            return {};
        }
        const QString carpeta = ruta.left(corte);
        if (!m_carpetas.contains(carpeta) && m_carpetas.size() > 500) {
            m_carpetas.removeIf([](const auto &apuntada) {
                return apuntada->estados.isEmpty();
            });
        }
        Carpeta &datos = m_carpetas[carpeta];
        if (!enUnaNube(carpeta)) {
            datos.yaPintada = true; // puede que después se monte ahí una nube
            return {};
        }
        QString &estado = datos.estados[ruta.mid(corte + 1)];
        if (estado.isEmpty()) {
            pedir(carpeta, datos);
            return {};
        }
        return {icono(estado)};
    }

private:
    struct Carpeta {
        QHash<QString, QString> estados; // archivo -> estado (vacío: aún no se sabe)
        bool yaPintada = false; // Dolphin preguntó por archivos que no quedaron en «estados»
        QElapsedTimer pedida;
    };

    static QString icono(const QString &estado)
    {
        return QLatin1String("emblem-nubes-") + estado;
    }

    static bool dentro(const QString &carpeta, const QString &raiz)
    {
        return carpeta == raiz || carpeta.startsWith(raiz + QLatin1Char('/'));
    }

    bool enUnaNube(const QString &carpeta) const
    {
        return std::any_of(m_raices.cbegin(), m_raices.cend(), [&](const QString &raiz) {
            return dentro(carpeta, raiz);
        });
    }

    void conectar()
    {
        const QString ruta = QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation)
            + QLatin1String("/nubes-rclone/iconos.sock");
        if (m_canal.state() == QLocalSocket::UnconnectedState && QFileInfo::exists(ruta)) {
            m_canal.connectToServer(ruta);
        }
    }

    void pedir(const QString &carpeta, Carpeta &datos)
    {
        if (datos.pedida.isValid() && datos.pedida.elapsed() < 3000) {
            return;
        }
        datos.pedida.start();
        m_canal.write("carpeta " + QUrl::toPercentEncoding(carpeta, "/") + '\n');
    }

    void leer()
    {
        while (m_canal.canReadLine()) {
            const QList<QByteArray> palabras = m_canal.readLine().trimmed().split(' ');
            const QString ruta = QUrl::fromPercentEncoding(palabras.last());
            if (palabras.size() == 3 && palabras[0] == "estado") {
                anotar(ruta, QString::fromLatin1(palabras[1]));
            } else if (palabras.size() == 2 && palabras[0] == "raiz") {
                m_raices.append(ruta);
                for (auto it = m_carpetas.begin(); it != m_carpetas.end(); ++it) {
                    if (dentro(it.key(), ruta)) {
                        pedir(it.key(), *it);
                    }
                }
            } else if (palabras.size() == 2 && palabras[0] == "sin") {
                m_raices.removeAll(ruta);
                borrar(ruta);
            } else if (palabras.size() == 2 && palabras[0] == "olvida") {
                m_carpetas[ruta] = Carpeta();
                m_carpetas[ruta].yaPintada = true;
            }
        }
    }

    void anotar(const QString &ruta, const QString &estado)
    {
        const int corte = ruta.lastIndexOf(QLatin1Char('/'));
        const auto carpeta = m_carpetas.find(ruta.left(corte));
        if (carpeta == m_carpetas.end() || !enUnaNube(carpeta.key())) {
            return;
        }
        const QString nombre = ruta.mid(corte + 1);
        const bool avisar = carpeta->yaPintada || carpeta->estados.contains(nombre);
        QString &apuntado = carpeta->estados[nombre];
        if (apuntado != estado) {
            apuntado = estado;
            if (avisar) { // si no, Dolphin todavía no lo ha pintado: ya preguntará
                Q_EMIT overlaysChanged(QUrl::fromLocalFile(ruta), {icono(estado)});
            }
        }
    }

    // La nube de esa carpeta se desmontó, o se apagaron los íconos. Al avisar a Dolphin, él
    // vuelve a preguntar por lo que tiene abierto, así que solo eso se vuelve a apuntar.
    void borrar(const QString &raiz)
    {
        QStringList rutas;
        for (auto it = m_carpetas.begin(); it != m_carpetas.end();) {
            if (!dentro(it.key(), raiz)) {
                ++it;
                continue;
            }
            for (auto archivo = it->estados.cbegin(); archivo != it->estados.cend(); ++archivo) {
                rutas.append(it.key() + QLatin1Char('/') + archivo.key());
            }
            it = m_carpetas.erase(it);
        }
        for (const QString &ruta : std::as_const(rutas)) {
            Q_EMIT overlaysChanged(QUrl::fromLocalFile(ruta), {});
        }
    }

    void seFue()
    {
        const QStringList raices = m_raices;
        m_raices.clear();
        for (const QString &raiz : raices) {
            borrar(raiz);
        }
        m_reintento.start();
    }

    QLocalSocket m_canal;
    QTimer m_reintento;
    QStringList m_raices;
    QHash<QString, Carpeta> m_carpetas;
};

#include "nubes_dolphin.moc"
