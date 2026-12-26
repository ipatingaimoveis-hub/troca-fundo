"""Define o usuário e a senha direto no servidor: python -m app.senha"""
import getpass
from .auth import set_password


def main():
    user = input("Nome de usuário: ").strip()
    while True:
        first = getpass.getpass("Senha (mínimo 10 caracteres, não aparece na tela): ")
        if len(first) < 10:
            print("Senha curta demais.")
        elif first != getpass.getpass("Repita a senha: "):
            print("As senhas não são iguais.")
        else:
            break
    set_password(user, first)
    print("Pronto. Senha salva (apenas o código embaralhado dela).")


if __name__ == "__main__":
    main()
