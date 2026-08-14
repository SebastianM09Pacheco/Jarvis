import json
from gamehub.db.database import SessionLocal
from gamehub.db.models import Consola

def main():
    with SessionLocal() as session:
        genesis = session.query(Consola).filter_by(nombre="Sega Genesis / Mega Drive").first()
        ps1 = session.query(Consola).filter_by(nombre="PlayStation").first()

        print("=== ESTADO ANTES DEL UPDATE ===")
        if genesis:
            print(f"Genesis: extensiones={genesis.extensiones_soportadas}")
        else:
            print("Genesis no existe.")

        if ps1:
            print(f"PS1: extensiones={ps1.extensiones_soportadas}, core={ps1.core_retroarch}")
        else:
            print("PS1 no existe.")

        # Update Genesis
        if genesis:
            genesis.extensiones_soportadas = json.dumps(["md", "gen", "smd"])

        # Update PS1
        if ps1:
            ps1.extensiones_soportadas = json.dumps(["bin", "cue", "chd", "iso", "img", "pbp", "mdf", "mds"])
            ps1.core_retroarch = "mednafen_psx_hw_libretro"
        else:
            ps1 = Consola(
                nombre="PlayStation",
                core_retroarch="mednafen_psx_hw_libretro",
                extensiones_soportadas=json.dumps(["bin", "cue", "chd", "iso", "img", "pbp", "mdf", "mds"]),
                color_primario="#0D47A1",
                color_acento="#BBDEFB"
            )
            session.add(ps1)

        session.commit()

        print("\n=== ESTADO DESPUÉS DEL UPDATE ===")
        if genesis:
            print(f"Genesis: extensiones={genesis.extensiones_soportadas}")
        if ps1:
            print(f"PS1: extensiones={ps1.extensiones_soportadas}, core={ps1.core_retroarch}")

if __name__ == "__main__":
    main()
