# Stem Splitter (desktop)

Separa cualquier canción en pistas (voz, batería, bajo, otros, y opcionalmente
piano/guitarra) usando [Demucs](https://github.com/facebookresearch/demucs),
ejecutándose **100% en tu ordenador** — sin subir el audio a ningún servidor.

Reconstruye, como aplicación de escritorio para Windows, las funcionalidades
de la web que antes vivía en Vercel: elegir 2/4/6 stems, modo "alta calidad"
(`htdemucs_ft`), y descarga de cada pista o de un .zip con todas.

## Por qué ya no hay "servidor"

La versión web original fallaba a veces a mitad de la separación porque todo
el proceso (subida + separación con Demucs, que puede tardar minutos) corría
dentro de una única petición HTTP a un servidor remoto con límites de tiempo
y de tamaño de subida. Aquí la subida solo guarda el archivo en disco y encola
un trabajo; un hilo en segundo plano hace la separación sin ningún límite de
tiempo, y cualquier fallo (archivo corrupto, formato no soportado, etc.) se
captura y se muestra como un error claro en la interfaz en lugar de dejar el
proceso colgado.

## Desarrollo local

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python launcher.py
```

Esto arranca el servidor Flask en segundo plano y lo muestra en una ventana
de escritorio nativa (vía [pywebview](https://pywebview.flowrl.com/), motor
EdgeChromium/WebView2 en Windows) — no se abre ninguna pestaña del
navegador del sistema. Todo el trabajo (incluida la separación con Demucs)
sigue corriendo 100% dentro de este mismo proceso, en tu máquina. La primera
vez que separes
una canción, Demucs descargará el modelo correspondiente desde Hugging Face
(requiere conexión a internet); las siguientes veces se usa el modelo en caché.

## Generar el .exe

```powershell
pyinstaller stem_splitter.spec
```

El ejecutable queda en `dist/StemSplitter.exe`.

## GitHub Actions

El workflow `.github/workflows/build-exe.yml` compila el `.exe` en un runner
de Windows en cada push a `main` y en cada tag `vX.Y.Z` publica un
[Release](../../releases) con el ejecutable adjunto.

Para publicar una versión:

```powershell
git tag v1.0.0
git push origin v1.0.0
```
