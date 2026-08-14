"""
gamehub/scripts/registrar_n64_local.py
======================================
Script standalone para registrar un proveedor local de N64 en GameHub
y disparar el escaneo de la biblioteca.

Uso:
    python -m gamehub.scripts.registrar_n64_local
"""

import sys
import time
import json

try:
    import requests
except ImportError:
    print("Error: la librería 'requests' no está instalada.")
    print("Instalala corriendo: pip install requests")
    sys.exit(1)

BASE_URL = "http://127.0.0.1:8765"
PROVEEDOR_NOMBRE = "Mis ROMs N64"
PROVEEDOR_RUTA = "C:/ROMs/N64"

def main():
    print("==========================================")
    print(" GameHub - Registro de Proveedor Local N64")
    print("==========================================\n")
    
    print("Comprobando conexión con GameHub...")
    try:
        resp = requests.get(f"{BASE_URL}/health", timeout=5)
        resp.raise_for_status()
    except requests.exceptions.RequestException:
        print("\n[!] GameHub no está corriendo o no responde.")
        print(f"Levantalo primero ejecutando en otra terminal:")
        print(f"  uvicorn gamehub.api.main:app --host {BASE_URL.split('//')[1].split(':')[0]} --port {BASE_URL.split(':')[-1]}")
        sys.exit(1)

    print("Conexión exitosa.\n")

    # 1. Registrar proveedor
    print(f"[*] Verificando proveedor '{PROVEEDOR_NOMBRE}'...")
    try:
        proveedores = requests.get(f"{BASE_URL}/config/proveedores").json()
        proveedor_existente = next((p for p in proveedores if p["nombre"] == PROVEEDOR_NOMBRE), None)
        
        if proveedor_existente:
            print(f"    -> El proveedor ya existe (ID: {proveedor_existente['id']}). Se omite la creación.")
        else:
            print(f"    -> Creando proveedor apuntando a '{PROVEEDOR_RUTA}'...")
            payload = {
                "tipo": "local",
                "nombre": PROVEEDOR_NOMBRE,
                "configuracion": {"rutas": [PROVEEDOR_RUTA]}
            }
            res = requests.post(f"{BASE_URL}/config/proveedores", json=payload)
            res.raise_for_status()
            print("    -> ¡Proveedor registrado exitosamente!")
    except Exception as e:
        print(f"\n[!] Error al gestionar el proveedor: {e}")
        sys.exit(1)

    # 2. Escanear
    print("\n[*] Iniciando escaneo de biblioteca...")
    try:
        res = requests.post(f"{BASE_URL}/biblioteca/escanear")
        if res.status_code == 409:
            print("    -> Ya hay un escaneo en progreso.")
        else:
            res.raise_for_status()
            print("    -> Escaneo disparado. Esperando a que termine", end="")
            
        # 3. Esperar a que el background task inicie y tome el lock
        for _ in range(10):
            estado = requests.get(f"{BASE_URL}/biblioteca/escanear/estado").json()
            if estado["en_progreso"]:
                break
            time.sleep(0.1)

        # Ahora sí, esperar a que termine
        while True:
            estado = requests.get(f"{BASE_URL}/biblioteca/escanear/estado").json()
            if not estado["en_progreso"]:
                break
            time.sleep(0.5)
            print(".", end="", flush=True)
            
        print("\n    -> ¡Escaneo completado!")
        
        resultado = estado.get("ultimo_resultado")
        if resultado:
            print(f"\nResumen del escaneo:")
            print(f"  + Nuevos agregados: {resultado.get('nuevos_agregados', 0)}")
            print(f"  ~ Actualizados:     {resultado.get('actualizados', 0)}")
            print(f"  - No encontrados:   {resultado.get('no_encontrados', 0)}")
            print(f"  * Metadata bajada:  {resultado.get('metadata_obtenida', 0)}")
        elif estado.get("ultimo_error"):
            print(f"\n[!] Error durante el escaneo: {estado['ultimo_error']}")
            
    except Exception as e:
        print(f"\n[!] Error al solicitar el escaneo: {e}")
        sys.exit(1)

    # 4. Listar juegos N64
    print("\n[*] Listado de juegos N64 detectados en la biblioteca:")
    try:
        # FastAPI restringe limit a 200 máximo (no 1000)
        resp = requests.get(f"{BASE_URL}/biblioteca/juegos?limit=200")
        resp.raise_for_status()
        juegos_res = resp.json()
        
        # Filtramos buscando indicios de Nintendo 64 (ID de consola o nombre)
        n64_juegos = []
        for j in juegos_res.get("juegos", []):
            consola = (j.get("consola") or "").lower()
            if "64" in consola or "n64" in consola or "nintendo 64" in consola:
                n64_juegos.append(j)
                
        if not n64_juegos:
            print("    No se encontró ningún juego de N64 luego del escaneo.")
        else:
            for j in n64_juegos:
                tiene_metadata = j.get("portada_url") is not None
                estado_meta = "Con Metadata" if tiene_metadata else "Sin Metadata"
                print(f"    - {j['nombre']} ({estado_meta})")
                
    except Exception as e:
        print(f"\n[!] Error consultando los juegos: {e}")

    print("\n==========================================")
    print(" Proceso finalizado.")
    print("==========================================")

if __name__ == "__main__":
    main()
