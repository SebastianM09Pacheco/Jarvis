import os
import sys
import urllib.request
import zipfile
import py7zr

# We will install to gamehub/retroarch
retroarch_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "retroarch")
retroarch_7z = os.path.join(retroarch_dir, "RetroArch.7z")
mupen_zip = os.path.join(retroarch_dir, "mupen64plus_next_libretro.dll.zip")
cores_dir = os.path.join(retroarch_dir, "RetroArch-Win64", "cores")

print(f"Creando carpeta {retroarch_dir}...")
os.makedirs(retroarch_dir, exist_ok=True)

# 1. Download RetroArch.7z
retroarch_url = "https://buildbot.libretro.com/stable/1.19.1/windows/x86_64/RetroArch.7z"
print(f"Descargando {retroarch_url} (esto puede demorar unos minutos)...")
if not os.path.exists(retroarch_7z):
    urllib.request.urlretrieve(retroarch_url, retroarch_7z)
    print("Descarga de RetroArch completada.")
else:
    print("RetroArch.7z ya existe, omitiendo descarga.")

# 2. Download and extract 7za.exe to handle the 7z extraction
# because py7zr doesn't support BCJ2 compression used by RetroArch.
seven_zip_url = "https://www.7-zip.org/a/7za920.zip"
seven_zip_zip = os.path.join(retroarch_dir, "7za920.zip")
print("Descargando 7-Zip standalone...")
if not os.path.exists(os.path.join(retroarch_dir, "7za.exe")):
    urllib.request.urlretrieve(seven_zip_url, seven_zip_zip)
    with zipfile.ZipFile(seven_zip_zip, 'r') as z:
        z.extract("7za.exe", path=retroarch_dir)
print("Extrayendo RetroArch en {} usando 7za.exe...".format(retroarch_dir))
import subprocess
subprocess.run([os.path.join(retroarch_dir, "7za.exe"), "x", "-y", retroarch_7z], cwd=retroarch_dir, check=True)
print("Extracción de RetroArch completada.")

# 3. Download Mupen64Plus-Next core
core_url = "https://buildbot.libretro.com/nightly/windows/x86_64/latest/mupen64plus_next_libretro.dll.zip"
print(f"Descargando {core_url}...")
os.makedirs(cores_dir, exist_ok=True)
if not os.path.exists(mupen_zip):
    urllib.request.urlretrieve(core_url, mupen_zip)
    print("Descarga del core completada.")

# 4. Extract Core
print("Extrayendo core...")
with zipfile.ZipFile(mupen_zip, 'r') as zip_ref:
    zip_ref.extractall(cores_dir)

print("\n¡Instalación de RetroArch y core de N64 completada con éxito!")
