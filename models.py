from app import db, login_manager, app
from flask_login import UserMixin
import secrets
import hashlib
import hmac

ID_TYPE = db.BigInteger().with_variant(db.Integer, 'sqlite')

# Flask-Login requires this callback to load a user from the session
@login_manager.user_loader
def load_user(user_id):
    try:
        identifier, credential = user_id.split(':', 1)
        user = db.session.get(Usuario, int(identifier))
    except (ValueError, AttributeError):
        return None
    return user if user and user.is_active and hmac.compare_digest(
        credential, user.get_id().split(':', 1)[1]) else None

class Organizacao(db.Model):
    __tablename__ = 'organizacoes'
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(180), nullable=False)
    slug = db.Column(db.String(80), unique=True, nullable=False, index=True)
    subdominio = db.Column(db.String(63), unique=True, nullable=True, index=True)
    ativo = db.Column(db.Boolean, nullable=False, default=True)
    criado_em = db.Column(db.TIMESTAMP, server_default=db.func.current_timestamp(), nullable=False)
    logo_data = db.Column(db.LargeBinary)
    logo_mime_type = db.Column(db.String(80))
    logo_nome_arquivo = db.Column(db.String(255))
    logo_atualizada_em = db.Column(db.TIMESTAMP)
    municipio = db.Column(db.String(180))
    orgao = db.Column(db.String(180))
    rodape_documento = db.Column(db.Text)
    emissao_eletronica_protocolista_enabled = db.Column(db.Boolean, nullable=False, default=False)
    portal_servidor_remoto_enabled = db.Column(db.Boolean, nullable=False, default=False)
    autorizacao_protocolos_enabled = db.Column(db.Boolean, nullable=False, default=False)
    consulta_publica_tramitacao_enabled = db.Column(db.Boolean, nullable=False, default=True)
    portal_tramitacao_enabled = db.Column(db.Boolean, nullable=False, default=True)
    nivel_garantia_assinatura = db.Column(db.String(20), nullable=False, default='interno')


class OrganizacaoSubdominioAlias(db.Model):
    """Endereços anteriores continuam apontando ao mesmo cliente."""
    __tablename__ = 'organizacao_subdominios_alias'
    id = db.Column(db.Integer, primary_key=True)
    organizacao_id = db.Column(db.Integer, db.ForeignKey('organizacoes.id'), nullable=False, index=True)
    subdominio = db.Column(db.String(63), nullable=False, unique=True, index=True)
    criado_em = db.Column(db.TIMESTAMP, server_default=db.func.current_timestamp(), nullable=False)
    organizacao = db.relationship('Organizacao')


class OrganizacaoCapacidadeEvento(db.Model):
    """Histórico append-only das capacidades liberadas pelo administrador geral."""
    __tablename__ = 'organizacao_capacidade_eventos'
    id = db.Column(ID_TYPE, primary_key=True)
    organizacao_id = db.Column(db.Integer, db.ForeignKey('organizacoes.id'), nullable=False, index=True)
    alterado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    emissao_eletronica_protocolista_enabled = db.Column(db.Boolean, nullable=False)
    portal_servidor_remoto_enabled = db.Column(db.Boolean, nullable=False)
    nivel_garantia_assinatura = db.Column(db.String(20), nullable=False)
    autorizacao_protocolos_enabled = db.Column(db.Boolean, nullable=False, default=False)
    motivo = db.Column(db.String(500))
    criado_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)

    organizacao = db.relationship('Organizacao', foreign_keys=[organizacao_id])
    alterado_por = db.relationship('Usuario', foreign_keys=[alterado_por_id])

class TenantMixin:
    tenant_id = db.Column(db.Integer, db.ForeignKey('organizacoes.id'), nullable=False, index=True)

class Usuario(TenantMixin, db.Model, UserMixin):
    __tablename__ = 'usuarios'
    tenant_id = db.Column(db.Integer, db.ForeignKey('organizacoes.id'), nullable=True, index=True)
    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'login', name='uq_usuario_tenant_login'),
        db.UniqueConstraint('tenant_id', 'servidor_id', name='uq_usuario_tenant_servidor'),
    )
    id = db.Column(db.Integer, primary_key=True)
    nome_completo = db.Column(db.Text)
    cpf = db.Column(db.String)
    status = db.Column(db.Text, default='ativo')
    nome = db.Column(db.Text, nullable=False)
    login = db.Column(db.Text, nullable=False)
    senha = db.Column(db.Text, nullable=False)
    tipo = db.Column(db.Text, nullable=False)
    pode_autorizar = db.Column(db.Boolean, nullable=False, default=False)
    is_platform_admin = db.Column(db.Boolean, nullable=False, default=False)
    email = db.Column(db.Text)
    cargo = db.Column(db.String(180))
    telefone = db.Column(db.String(30))
    endereco = db.Column(db.Text)
    deve_trocar_senha = db.Column(db.Boolean, nullable=False, default=False)
    pin_hash = db.Column(db.Text)
    pin_erros = db.Column(db.Integer, nullable=False, default=0)
    pin_bloqueado_ate = db.Column(db.TIMESTAMP(timezone=True))
    pin_redefinicao_hash = db.Column(db.String(64))
    pin_redefinicao_expira_em = db.Column(db.TIMESTAMP(timezone=True))
    pin_redefinicao_erros = db.Column(db.Integer, nullable=False, default=0)
    lotacao_id = db.Column(ID_TYPE, db.ForeignKey('lotacoes.id'))
    servidor_id = db.Column(ID_TYPE, db.ForeignKey('servidores.id'))
    organizacao = db.relationship('Organizacao')
    servidor = db.relationship('Servidor', foreign_keys=[servidor_id])
    lotacao = db.relationship('Lotacao', foreign_keys=[lotacao_id])

    def get_id(self):
        credential = hmac.new(app.config['SECRET_KEY'].encode(),
                              f'{self.id}:{self.senha}'.encode(), hashlib.sha256).hexdigest()
        return f'{self.id}:{credential}'

    @property
    def is_active(self):
        return self.status == 'ativo' and (self.is_platform_admin or
            (self.organizacao is not None and self.organizacao.ativo))


class PesquisaSalva(TenantMixin, db.Model):
    __tablename__ = 'pesquisas_salvas'
    __table_args__ = (db.UniqueConstraint('tenant_id','usuario_id','nome',name='uq_pesquisa_pessoal'),)
    id = db.Column(ID_TYPE, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    nome = db.Column(db.String(80), nullable=False)
    filtros = db.Column(db.Text, nullable=False)
    ativo = db.Column(db.Boolean, nullable=False, default=True)


class PreferenciaAlerta(TenantMixin, db.Model):
    __tablename__ = 'preferencias_alerta'
    __table_args__ = (db.UniqueConstraint('tenant_id','usuario_id',name='uq_alerta_pessoal'),)
    id = db.Column(ID_TYPE, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    ativo = db.Column(db.Boolean, nullable=False, default=True)
    antecedencia_dias = db.Column(db.Integer, nullable=False, default=3)


class ModeloDespacho(TenantMixin, db.Model):
    __tablename__ = 'modelos_despacho'
    id = db.Column(ID_TYPE, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    assunto = db.Column(db.String(250), nullable=False)
    texto = db.Column(db.Text, nullable=False)
    conteudo_delta = db.Column(db.Text)
    ativo = db.Column(db.Boolean, nullable=False, default=True)
    atualizado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    atualizado_em = db.Column(db.TIMESTAMP(timezone=True), nullable=False, server_default=db.func.now())


class AtividadeUsuario(TenantMixin, db.Model):
    __tablename__ = 'atividade_usuarios'
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id', ondelete='CASCADE'), primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('organizacoes.id'), nullable=False, index=True)
    ultimo_acesso_em = db.Column(db.TIMESTAMP(timezone=True), nullable=False, index=True)


class PortalSessao(TenantMixin, db.Model):
    __tablename__ = 'portal_sessoes'
    id = db.Column(ID_TYPE, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    identificador_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    dispositivo = db.Column(db.String(180), nullable=False)
    criada_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)
    ultimo_acesso_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)
    expira_em = db.Column(db.TIMESTAMP(timezone=True), nullable=False)
    encerrada_em = db.Column(db.TIMESTAMP(timezone=True))


class PortalRecuperacao(TenantMixin, db.Model):
    __tablename__ = 'portal_recuperacoes'
    id = db.Column(ID_TYPE, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    gerado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    criado_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)
    expira_em = db.Column(db.TIMESTAMP(timezone=True), nullable=False)
    utilizado_em = db.Column(db.TIMESTAMP(timezone=True))

class Protocolo(TenantMixin, db.Model):
    __tablename__ = 'protocolos'
    __table_args__ = (db.UniqueConstraint('tenant_id', 'numero', name='uq_protocolo_tenant_numero'),)
    id = db.Column(db.Integer, primary_key=True)
    visto = db.Column(db.Boolean, default=False)
    numero = db.Column(db.String)
    nome = db.Column(db.String)
    matricula = db.Column(db.String)
    endereco = db.Column(db.Text)
    municipio = db.Column(db.String)
    bairro = db.Column(db.String)
    cep = db.Column(db.String)
    telefone = db.Column(db.String)
    cpf = db.Column(db.String)
    rg = db.Column(db.String)
    cargo = db.Column(db.String)
    lotacao = db.Column(db.String)
    unidade_exercicio = db.Column(db.String)
    tipo_requerimento = db.Column(db.String)
    requer_ao = db.Column(db.Text)
    data_solicitacao = db.Column(db.Date)
    prazo_em = db.Column(db.Date)
    observacoes = db.Column(db.Text)
    responsavel = db.Column(db.String)
    criado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    requerente_servidor_id = db.Column(ID_TYPE, db.ForeignKey('servidores.id'))
    emitido_por_usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    retificacao_pendente = db.Column(db.Boolean, nullable=False, default=False)
    modalidade_abertura = db.Column(db.String(30), nullable=False, default='presencial_protocolista')
    setor_atual_id = db.Column(ID_TYPE, db.ForeignKey('lotacoes.id'))
    data_envio = db.Column(db.TIMESTAMP, server_default=db.func.current_timestamp())
    status = db.Column(db.String, default='Aberto')
    arquivado_em = db.Column(db.TIMESTAMP)
    excluido_em = db.Column(db.TIMESTAMP)
    finalizado_em = db.Column(db.TIMESTAMP)
    resultado_final = db.Column(db.Text)
    consulta_token = db.Column(db.String(64), unique=True, nullable=False,
                               default=lambda: secrets.token_urlsafe(32), index=True)

    # Relationships
    anexos = db.relationship('Anexo', backref='protocolo', lazy=True, cascade="all, delete-orphan")
    historico = db.relationship('HistoricoProtocolo', backref='protocolo', lazy=True, cascade="all, delete-orphan")
    movimentacoes = db.relationship('Movimentacao', backref='protocolo', lazy=True, cascade="all, delete-orphan")
    setor_atual = db.relationship('Lotacao', foreign_keys=[setor_atual_id])
    criado_por = db.relationship('Usuario', foreign_keys=[criado_por_id])
    emitido_por = db.relationship('Usuario', foreign_keys=[emitido_por_usuario_id])
    requerente_servidor = db.relationship('Servidor', foreign_keys=[requerente_servidor_id])
    emissoes_eletronicas = db.relationship('EmissaoEletronica', back_populates='protocolo',
                                           cascade='all, delete-orphan',
                                           order_by='EmissaoEletronica.versao')
    solicitacoes_complemento = db.relationship(
        'SolicitacaoComplemento', back_populates='protocolo', cascade='all, delete-orphan',
        order_by='SolicitacaoComplemento.criado_em')

    @property
    def emissao_eletronica(self):
        """Versão autenticada mais recente, preservando compatibilidade com as telas."""
        return self.emissoes_eletronicas[-1] if self.emissoes_eletronicas else None

    @property
    def aguardando_recebimento_inicial(self):
        from protocol_status import INITIAL_RECEIPT_ACTIONS
        return self.modalidade_abertura == 'remota_requerente' and not any(
            evento.acao in INITIAL_RECEIPT_ACTIONS for evento in self.historico) and not (
                self.excluido_em or self.arquivado_em or self.status in ('FINALIZADO', 'CONCLUÍDO', 'ARQUIVADO'))

    @property
    def recebido_automaticamente(self):
        return any(h.acao == 'RECEBIMENTO_AUTOMATICO' for h in self.historico)

    @property
    def complemento_pendente(self):
        return any(s.status == 'PENDENTE' for s in self.solicitacoes_complemento)

    @property
    def responsavel_exibicao(self):
        abertas = [p for p in self.providencias if not p.concluida_em]
        if abertas:
            nomes = []
            for p in abertas:
                m = p.movimento_atual
                if m and m.recebido_por:
                    nomes.append(m.recebido_por.nome_completo or m.recebido_por.nome)
                elif m:
                    nomes.append('Aguardando recebimento — ' + (m.destinatario_usuario.nome if m.destinatario_usuario else m.setor_destino.nome))
            return '; '.join(dict.fromkeys(nomes))
        if self.providencias:
            return 'Providências concluídas'
        if self.recebido_automaticamente and not self.responsavel:
            return 'Equipe de protocolo'
        return 'Aguardando recebimento' if self.aguardando_recebimento_inicial else (self.responsavel or 'Não definido')

    autorizacoes = db.relationship('AutorizacaoProtocolo', back_populates='protocolo',
                                    lazy='selectin', order_by='AutorizacaoProtocolo.id')

    @property
    def autorizacao_pendente(self):
        return next((a for a in self.autorizacoes if a.status == 'PENDENTE'), None)

    @property
    def conclusao_estimada(self):
        return bool(self.finalizado_em and any(
            h.acao == 'CONCLUSAO_ESTIMADA_ACERVO' and h.data_movimentacao == self.finalizado_em
            for h in self.historico))

    @property
    def status_exibicao(self):
        from protocol_status import canonical_status
        if self.autorizacao_pendente:
            return 'AGUARDANDO AUTORIZAÇÃO'
        return 'AGUARDANDO RECEBIMENTO' if self.aguardando_recebimento_inicial else canonical_status(self.status)

    @property
    def envio_requerente(self):
        return next((e for e in self.emissoes_eletronicas if e.metodo == 'conta_individual'), None)


class DuplicacaoProtocolo(TenantMixin, db.Model):
    """Resultado durável de uma solicitação administrativa de duplicação."""
    __tablename__ = 'duplicacoes_protocolos'
    __table_args__ = (db.UniqueConstraint('tenant_id', 'chave', name='uq_duplicacao_chave'),)
    id = db.Column(ID_TYPE, primary_key=True)
    chave = db.Column(db.String(64), nullable=False)
    origem_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=False)
    novo_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=False, unique=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    modo = db.Column(db.String(30), nullable=False)
    conteudo_hash = db.Column(db.String(64), nullable=False)
    numero_origem = db.Column(db.String(80), nullable=False)
    criado_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)


class EmissaoEletronica(TenantMixin, db.Model):
    """Evidência imutável da emissão eletrônica do requerimento/protocolo."""
    __tablename__ = 'emissoes_eletronicas'
    id = db.Column(ID_TYPE, primary_key=True)
    __table_args__ = (db.UniqueConstraint('tenant_id', 'protocolo_id', 'versao',
                                          name='uq_emissao_protocolo_versao'),)
    protocolo_id = db.Column(ID_TYPE, db.ForeignKey('protocolos.id'), nullable=False, index=True)
    versao = db.Column(db.Integer, nullable=False, default=1)
    substitui_emissao_id = db.Column(ID_TYPE, db.ForeignKey('emissoes_eletronicas.id'))
    emitido_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    pdf_anexo_id = db.Column(ID_TYPE, db.ForeignKey('anexos.id'), nullable=False, unique=True)
    token_publico = db.Column(db.String(64), nullable=False, unique=True, index=True)
    codigo_publico = db.Column(db.String(20), nullable=False, unique=True, index=True)
    pdf_sha256 = db.Column(db.String(64), nullable=False)
    metodo = db.Column(db.String(40), nullable=False, default='senha_individual')
    nivel_garantia = db.Column(db.String(20), nullable=False, default='interno')
    declaracao = db.Column(db.Text, nullable=False)
    nome_emitente = db.Column(db.String(180), nullable=False)
    login_emitente = db.Column(db.String(80), nullable=False)
    ip_hash = db.Column(db.String(64), nullable=False)
    user_agent_hash = db.Column(db.String(64), nullable=False)
    emitido_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='VALIDA')
    cancelado_em = db.Column(db.TIMESTAMP(timezone=True))
    cancelado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    motivo_cancelamento = db.Column(db.Text)

    protocolo = db.relationship('Protocolo', back_populates='emissoes_eletronicas', foreign_keys=[protocolo_id])
    emitido_por = db.relationship('Usuario', foreign_keys=[emitido_por_id])
    pdf_anexo = db.relationship('Anexo', foreign_keys=[pdf_anexo_id])
    substitui_emissao = db.relationship('EmissaoEletronica', remote_side=[id],
                                        foreign_keys=[substitui_emissao_id])

    @property
    def situacao_documento(self):
        # Receber um envio do portal acrescenta a assinatura do responsável;
        # não é uma correção dos dados enviados. Abrange também registros legados.
        if self.status == 'RETIFICADA' and self.metodo == 'conta_individual' and any(
                item.substitui_emissao_id == self.id and item.metodo == 'pin_pessoal'
                for item in self.protocolo.emissoes_eletronicas):
            return 'SUBSTITUIDA'
        return self.status

class DespachoProtocolo(TenantMixin, db.Model):
    """Manifestação formal e PDF preservados no momento do registro."""
    __tablename__ = 'despachos_protocolos'
    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'protocolo_id', 'numero', name='uq_despacho_numero'),
        db.UniqueConstraint('tenant_id', 'protocolo_id', 'envio_token', name='uq_despacho_envio'),
    )
    id = db.Column(ID_TYPE, primary_key=True)
    protocolo_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=False, index=True)
    numero = db.Column(db.Integer, nullable=False)
    protocolo_numero = db.Column(db.Text, nullable=False)
    texto = db.Column(db.Text, nullable=False)
    autor_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    autor_nome = db.Column(db.Text, nullable=False)
    autor_setor = db.Column(db.Text)
    autor_cargo = db.Column(db.String(180))
    criado_em = db.Column(db.TIMESTAMP(timezone=True), nullable=False)
    envio_token = db.Column(db.String(80), nullable=False)
    file_name = db.Column(db.Text, nullable=False)
    storage_path = db.Column(db.Text, nullable=False)
    storage_backend = db.Column(db.String(20), nullable=False)
    file_hash = db.Column(db.String(64), nullable=False)
    file_data = db.Column(db.LargeBinary)
    protocolo = db.relationship('Protocolo', backref=db.backref('despachos', order_by='DespachoProtocolo.numero'))
    excluido_em = db.Column(db.TIMESTAMP(timezone=True))
    excluido_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    motivo_exclusao = db.Column(db.Text)
    assunto = db.Column(db.String(250))
    conteudo_delta = db.Column(db.Text)


class Anexo(TenantMixin, db.Model):
    __tablename__ = 'anexos'
    id = db.Column(ID_TYPE, primary_key=True)
    protocolo_id = db.Column(ID_TYPE, db.ForeignKey('protocolos.id'), nullable=False)
    file_name = db.Column(db.Text, nullable=False)
    storage_path = db.Column(db.Text, nullable=False)
    storage_backend = db.Column(db.String(20), nullable=False, default='database')
    file_hash = db.Column(db.String(64))
    file_size = db.Column(db.BigInteger, nullable=False)
    mime_type = db.Column(db.Text, nullable=False)
    file_data = db.Column(db.LargeBinary)
    documento_chave = db.Column(db.String(120), nullable=False, default='anexo')
    versao = db.Column(db.Integer, nullable=False, default=1)
    enviado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    solicitacao_complemento_id = db.Column(
        ID_TYPE, db.ForeignKey('solicitacoes_complemento.id'), index=True)
    enviado_por = db.relationship('Usuario', foreign_keys=[enviado_por_id])
    created_at = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now())


class SolicitacaoComplemento(TenantMixin, db.Model):
    """Pedido auditável para juntar documentos sem alterar o requerimento autenticado."""
    __tablename__ = 'solicitacoes_complemento'
    id = db.Column(ID_TYPE, primary_key=True)
    protocolo_id = db.Column(ID_TYPE, db.ForeignKey('protocolos.id'), nullable=False, index=True)
    solicitado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    motivo = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), nullable=False, default='PENDENTE', index=True)
    criado_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)
    atendido_em = db.Column(db.TIMESTAMP(timezone=True))
    atendido_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))

    protocolo = db.relationship('Protocolo', back_populates='solicitacoes_complemento')
    solicitado_por = db.relationship('Usuario', foreign_keys=[solicitado_por_id])
    atendido_por = db.relationship('Usuario', foreign_keys=[atendido_por_id])
    anexos = db.relationship('Anexo', backref='solicitacao_complemento', lazy=True)

class HistoricoProtocolo(TenantMixin, db.Model):
    __tablename__ = 'historico_protocolos'
    id = db.Column(db.Integer, primary_key=True)
    protocolo_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=True)
    status = db.Column(db.String)
    responsavel = db.Column(db.String)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    acao = db.Column(db.String(80), nullable=False, default='ATUALIZACAO')
    observacao = db.Column(db.Text)
    data_movimentacao = db.Column(db.TIMESTAMP, server_default=db.func.current_timestamp())
    evento_uuid = db.Column(db.String(36), unique=True, index=True)


class AuditoriaEvento(TenantMixin, db.Model):
    __tablename__ = 'auditoria_eventos'
    __table_args__ = (db.UniqueConstraint('tenant_id', 'sequencia', name='uq_auditoria_tenant_sequencia'),)
    id = db.Column(ID_TYPE, primary_key=True)
    sequencia = db.Column(db.BigInteger, nullable=False)
    protocolo_id = db.Column(db.Integer, index=True)
    usuario_id = db.Column(db.Integer)
    acao = db.Column(db.String(80), nullable=False)
    payload = db.Column(db.Text, nullable=False)
    hash_anterior = db.Column(db.String(64), nullable=False)
    hash_atual = db.Column(db.String(64), nullable=False)
    criado_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)

class Movimentacao(TenantMixin, db.Model):
    __tablename__ = 'movimentacoes'
    id = db.Column(db.Integer, primary_key=True)
    protocolo_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=False)
    setor_origem_id = db.Column(ID_TYPE, db.ForeignKey('lotacoes.id'))
    setor_destino_id = db.Column(ID_TYPE, db.ForeignKey('lotacoes.id'), nullable=False)
    destinatario_usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    enviado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    recebido_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    enviado_em = db.Column(db.TIMESTAMP, server_default=db.func.current_timestamp(), nullable=False)
    recebido_em = db.Column(db.TIMESTAMP)
    observacao = db.Column(db.Text)
    providencia_id = db.Column(db.Integer, db.ForeignKey('providencias_protocolos.id'), index=True)
    envio_token = db.Column(db.String(100))
    recebido_por = db.relationship('Usuario', foreign_keys=[recebido_por_id])
    setor_origem = db.relationship('Lotacao', foreign_keys=[setor_origem_id])
    setor_destino = db.relationship('Lotacao', foreign_keys=[setor_destino_id])
    destinatario_usuario = db.relationship('Usuario', foreign_keys=[destinatario_usuario_id])


class ProvidenciaProtocolo(TenantMixin, db.Model):
    __tablename__ = 'providencias_protocolos'
    id = db.Column(db.Integer, primary_key=True)
    protocolo_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=False, index=True)
    criada_em = db.Column(db.TIMESTAMP, nullable=False, server_default=db.func.current_timestamp())
    concluida_em = db.Column(db.TIMESTAMP)
    concluida_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    resultado = db.Column(db.Text)
    protocolo = db.relationship('Protocolo', backref=db.backref('providencias', lazy=True))
    movimentos = db.relationship('Movimentacao', backref='providencia', order_by='Movimentacao.id')

    @property
    def movimento_atual(self):
        return self.movimentos[-1] if self.movimentos else None


class AcompanhamentoProtocolo(TenantMixin, db.Model):
    __tablename__ = 'acompanhamentos_protocolos'
    __table_args__ = (db.UniqueConstraint('tenant_id', 'protocolo_id', 'usuario_id', name='uq_acompanhamento_usuario_protocolo'),)
    id = db.Column(db.Integer, primary_key=True)
    protocolo_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=False, index=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)

class ConsultaPublicaTentativa(db.Model):
    __tablename__ = 'consulta_publica_tentativas'
    __table_args__ = (db.UniqueConstraint('protocolo_id', 'identificador_hash',
                                          name='uq_consulta_protocolo_identificador'),)
    id = db.Column(db.Integer, primary_key=True)
    protocolo_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=False, index=True)
    identificador_hash = db.Column(db.String(64), nullable=False)
    tentativas = db.Column(db.Integer, nullable=False, default=0)
    janela_iniciada_em = db.Column(db.TIMESTAMP, nullable=False, default=db.func.current_timestamp())
    bloqueado_ate = db.Column(db.TIMESTAMP)
    atualizado_em = db.Column(db.TIMESTAMP, nullable=False, default=db.func.current_timestamp(),
                              onupdate=db.func.current_timestamp())


class LoginTentativa(db.Model):
    __tablename__ = 'login_tentativas'
    id = db.Column(db.Integer, primary_key=True)
    identificador_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
    tentativas = db.Column(db.Integer, nullable=False, default=0)
    janela_iniciada_em = db.Column(db.TIMESTAMP, nullable=False, default=db.func.current_timestamp())
    bloqueado_ate = db.Column(db.TIMESTAMP)
    atualizado_em = db.Column(db.TIMESTAMP, nullable=False, default=db.func.current_timestamp(),
                              onupdate=db.func.current_timestamp())

class Lotacao(TenantMixin, db.Model):
    __tablename__ = 'lotacoes'
    __table_args__ = (db.UniqueConstraint('tenant_id', 'nome', name='uq_lotacao_tenant_nome'),)
    id = db.Column(ID_TYPE, primary_key=True)
    nome = db.Column(db.Text, nullable=False)
    ativo = db.Column(db.Boolean, default=True)

class Servidor(TenantMixin, db.Model):
    __tablename__ = 'servidores'
    __table_args__ = (db.UniqueConstraint('tenant_id', 'matricula', name='uq_servidor_tenant_matricula'),)
    id = db.Column(ID_TYPE, primary_key=True)
    matricula = db.Column(db.Text, nullable=False)
    nome = db.Column(db.Text)
    cpf = db.Column(db.String(11))
    nascimento = db.Column(db.Date)
    nome_mae = db.Column(db.Text)
    lotacao = db.Column(db.Text)
    cargo = db.Column(db.Text)
    unidade_de_exercicio = db.Column(db.Text)
    rg = db.Column(db.Text)
    endereco = db.Column(db.Text)
    bairro = db.Column(db.Text)
    municipio = db.Column(db.Text)
    cep = db.Column(db.Text)
    telefone = db.Column(db.Text)
    email = db.Column(db.Text)

    @property
    def pendencias_autocadastro(self):
        pendencias = []
        if not (self.nome or '').strip():
            pendencias.append('nome')
        if len(self.cpf or '') != 11 or not (self.cpf or '').isdigit():
            pendencias.append('CPF')
        if not self.nascimento:
            pendencias.append('data de nascimento')
        if not (self.nome_mae or '').strip():
            pendencias.append('nome da mãe')
        return pendencias


class PortalCadastro(TenantMixin, db.Model):
    __tablename__ = 'portal_cadastros'
    id = db.Column(ID_TYPE, primary_key=True)
    servidor_id = db.Column(ID_TYPE, db.ForeignKey('servidores.id'), nullable=False, index=True)
    email = db.Column(db.String(180), nullable=False)
    telefone = db.Column(db.String(30), nullable=False)
    endereco = db.Column(db.Text, nullable=False)
    senha_hash = db.Column(db.Text, nullable=False)
    codigo_hash = db.Column(db.String(64), nullable=False)
    tentativas = db.Column(db.Integer, nullable=False, default=0)
    expira_em = db.Column(db.TIMESTAMP(timezone=True), nullable=False)
    confirmado_em = db.Column(db.TIMESTAMP(timezone=True))

class TipoRequerimento(TenantMixin, db.Model):
    __tablename__ = 'tipos_requerimento'
    __table_args__ = (db.UniqueConstraint('tenant_id', 'nome', name='uq_tipo_tenant_nome'),)
    id = db.Column(ID_TYPE, primary_key=True)
    nome = db.Column(db.Text, nullable=False)
    ativo = db.Column(db.Boolean, default=True)

class EmailSistema(TenantMixin, db.Model):
    __tablename__ = 'emails_sistema'
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.Text, nullable=False)
    email = db.Column(db.Text, nullable=False)


class ChamadoSuporte(TenantMixin, db.Model):
    __tablename__ = 'chamados_suporte'
    id = db.Column(ID_TYPE, primary_key=True)
    assunto = db.Column(db.String(180), nullable=False)
    descricao = db.Column(db.Text, nullable=False)
    categoria = db.Column(db.String(40), nullable=False, default='OUTRO')
    prioridade = db.Column(db.String(20), nullable=False, default='NORMAL')
    status = db.Column(db.String(30), nullable=False, default='ABERTO', index=True)
    aberto_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    atribuido_a_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), index=True)
    criado_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)
    atualizado_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(),
                              onupdate=db.func.now(), nullable=False)
    encerrado_em = db.Column(db.TIMESTAMP(timezone=True))

    aberto_por = db.relationship('Usuario', foreign_keys=[aberto_por_id])
    atribuido_a = db.relationship('Usuario', foreign_keys=[atribuido_a_id])
    mensagens = db.relationship('MensagemSuporte', backref='chamado', lazy=True,
                                cascade='all, delete-orphan', order_by='MensagemSuporte.criado_em')


class MensagemSuporte(TenantMixin, db.Model):
    __tablename__ = 'mensagens_suporte'
    id = db.Column(ID_TYPE, primary_key=True)
    chamado_id = db.Column(ID_TYPE, db.ForeignKey('chamados_suporte.id'), nullable=False, index=True)
    autor_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    mensagem = db.Column(db.Text, nullable=False)
    criado_em = db.Column(db.TIMESTAMP(timezone=True), server_default=db.func.now(), nullable=False)

    autor = db.relationship('Usuario', foreign_keys=[autor_id])





class AutorizacaoProtocolo(TenantMixin, db.Model):
    __tablename__ = 'autorizacoes_protocolos'
    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'envio_token', name='uq_autorizacao_envio'),
        db.Index('uq_autorizacao_pendente', 'tenant_id', 'protocolo_id', unique=True,
                 postgresql_where=db.text("status = 'PENDENTE'"),
                 sqlite_where=db.text("status = 'PENDENTE'")),
        db.CheckConstraint("status IN ('PENDENTE','AUTORIZADO','NAO_AUTORIZADO')", name='ck_autorizacao_status'),
    )
    id = db.Column(db.Integer, primary_key=True)
    protocolo_id = db.Column(db.Integer, db.ForeignKey('protocolos.id'), nullable=False, index=True)
    solicitado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    autorizador_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    envio_token = db.Column(db.String(80), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='PENDENTE', index=True)
    solicitado_em = db.Column(db.TIMESTAMP(timezone=True), nullable=False, server_default=db.func.now())
    decidido_em = db.Column(db.TIMESTAMP(timezone=True))
    decidido_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'))
    decisor_nome = db.Column(db.String(180))
    decisor_login = db.Column(db.String(180))
    decisor_setor = db.Column(db.Text)
    decisor_cargo = db.Column(db.String(180))
    despacho_id = db.Column(db.Integer, db.ForeignKey("despachos_protocolos.id"))
    despacho = db.relationship("DespachoProtocolo", backref=db.backref("autorizacao", uselist=False))
    resumo = db.Column(db.Text, nullable=False)
    documento_id = db.Column(db.Integer, db.ForeignKey('anexos.id'))
    protocolo = db.relationship('Protocolo', back_populates='autorizacoes')
    solicitado_por = db.relationship('Usuario', foreign_keys=[solicitado_por_id])
    autorizador = db.relationship('Usuario', foreign_keys=[autorizador_id])
    documento = db.relationship('Anexo', foreign_keys=[documento_id])


class NotificacaoAutorizacao(TenantMixin, db.Model):
    __tablename__ = 'notificacoes_autorizacao'
    __table_args__ = (db.UniqueConstraint('tenant_id', 'autorizacao_id', 'usuario_id', name='uq_notificacao_autorizacao_usuario'),)
    id = db.Column(db.Integer, primary_key=True)
    autorizacao_id = db.Column(db.Integer, db.ForeignKey('autorizacoes_protocolos.id'), nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False, index=True)
    lida_em = db.Column(db.TIMESTAMP(timezone=True))
    autorizacao = db.relationship('AutorizacaoProtocolo')
