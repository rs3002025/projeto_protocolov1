"""Migração aditiva, restrita à tabela de recibos da duplicação.

O bootstrap normal chama db.create_all() e também cria esta tabela.
Este módulo permite o predeploy específico sem executar backfills existentes.
Não altera protocolos, arquivos ou credenciais.
"""


def upgrade(connection):
    from models import DuplicacaoProtocolo
    DuplicacaoProtocolo.__table__.create(bind=connection, checkfirst=True)


if __name__ == '__main__':
    from app import app, db
    with app.app_context(), db.engine.begin() as connection:
        upgrade(connection)
