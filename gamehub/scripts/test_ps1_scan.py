import httpx
import sys

def main():
    base_url = "http://127.0.0.1:8765"
    
    # 1. Register PS1 local provider
    print("Registrando proveedor PS1...")
    payload = {
        "tipo": "local",
        "nombre": "Mis ROMs PS1",
        "configuracion": {"rutas": ["C:/ROMs/PS1"]}
    }
    try:
        r = httpx.post(f"{base_url}/config/proveedores", json=payload, timeout=5.0)
        if r.status_code not in (200, 201):
            print(f"Error al registrar: {r.status_code} - {r.text}")
        else:
            print(f"Proveedor registrado: {r.json()['id']}")
    except Exception as e:
        print(f"Error: {e}")
        return

    # 2. Trigger scan
    print("Ejecutando escaneo...")
    try:
        r = httpx.post(f"{base_url}/biblioteca/escanear", timeout=60.0)
        print(f"Escaneo finalizado: {r.json()}")
    except Exception as e:
        print(f"Error: {e}")
        return

    # 3. List games for PS1
    print("Juegos en biblioteca para PS1:")
    try:
        r = httpx.get(f"{base_url}/biblioteca/juegos")
        juegos = r.json()
        ps1_juegos = [j for j in juegos if j.get("consola", {}).get("nombre") == "PlayStation"]
        for j in ps1_juegos:
            print(f"- {j['nombre']} ({j['ruta_rom']}) - {j.get('consola', {}).get('core_retroarch')}")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    main()
