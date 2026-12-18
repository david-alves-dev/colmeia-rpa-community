"""Last resort when a Colmeia RPA admin lost the phone and the recovery codes
and no other admin can reset it from the team page. On the VPS:

    docker exec -it $(docker ps -qf name=colmeia-rpa_app) python redefinir_2fa.py <e-mail>

The next login asks to set up two-step verification again.
"""

import sys

from sqlalchemy import delete, func, select

from auth import encerrar_acessos
from db import CodigoRecuperacao, SessionLocal, Usuario


def main() -> int:
    if len(sys.argv) != 2:
        print("uso: python redefinir_2fa.py <e-mail>")
        return 2
    email = sys.argv[1].strip().lower()
    with SessionLocal() as db:
        usuario = db.scalar(select(Usuario).where(func.lower(Usuario.email) == email))
        if usuario is None:
            print(f"Usuário não encontrado: {email}")
            return 1
        usuario.totp_segredo = None
        usuario.totp_ultimo_passo = None
        db.execute(delete(CodigoRecuperacao).where(CodigoRecuperacao.usuario_id == usuario.id))
        encerrar_acessos(db, usuario.id)
        db.commit()
    print(f"Verificação em duas etapas redefinida para {email}. Configure de novo no próximo login.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
