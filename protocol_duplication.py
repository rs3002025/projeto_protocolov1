"""Duplicação administrativa, com numeração e documentos numa só transação."""
import hashlib
import json
import os
import re
import secrets
import uuid
from types import SimpleNamespace

from flask import abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user
from itsdangerous import URLSafeTimedSerializer, BadSignature
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError

from forms import DuplicarProtocoloForm
from models import (db, Organizacao, Protocolo, DuplicacaoProtocolo, Anexo,
                    HistoricoProtocolo, EmissaoEletronica, DespachoProtocolo,
                    AutorizacaoProtocolo)

FIELDS = ('nome', 'matricula', 'endereco', 'municipio', 'bairro', 'cep', 'telefone',
          'cpf', 'rg', 'cargo', 'lotacao', 'unidade_exercicio', 'tipo_requerimento',
          'requer_ao', 'data_solicitacao', 'prazo_em', 'observacoes')


class DuplicationInputError(ValueError):
    pass


class DuplicationConflict(ValueError):
    pass


def numbers(number):
    match = re.fullmatch(r'(\d{1,18})/(\d{4})', number or '')
    if not match or int(match[1]) == 0:
        raise DuplicationConflict('A duplicação exige um protocolo com numeração principal, sem sufixo.')
    return number, f'{int(match[1]):04d}-A/{match[2]}'


def number_identity(number):
    match = re.fullmatch(r'(\d{1,18})(-A)?/(\d{4})(-A)?', number or '')
    if not match or (match[2] and match[4]):
        return None
    return int(match[1]), int(match[3]), bool(match[2] or match[4])


def renumber_blocker(source):
    scope = dict(tenant_id=source.tenant_id, protocolo_id=source.id)
    if EmissaoEletronica.query.filter_by(**scope).first() or Anexo.query.filter_by(
            **scope, documento_chave='protocolo-autenticado').first():
        return 'Este protocolo possui emissão eletrônica preservada. Mantenha o atual como principal.'
    if DespachoProtocolo.query.filter_by(**scope).first() or AutorizacaoProtocolo.query.filter_by(**scope).first():
        return 'Este protocolo possui documento formal com numeração preservada. Mantenha o atual como principal.'
    return None


def serializer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='duplicar-protocolo-v1')


def request_hash(values, mode, uploads):
    payload = {'campos': {key: str(value or '') for key, value in values.items()}, 'modo': mode,
               'arquivos': [(name, mime, hashlib.sha256(data).hexdigest()) for name, data, mime in uploads]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class UploadBatch:
    """Só compensa objetos novos desta operação; nunca altera arquivos existentes."""
    def __init__(self):
        from app import bucket_client
        self.client = bucket_client()
        self.bucket = os.environ.get('AWS_S3_BUCKET_NAME')
        self.keys = []
        self.owner = uuid.uuid4().hex

    def attachment(self, protocol, name, data, mime, document_key, version=1):
        digest = hashlib.sha256(data).hexdigest()
        if self.client:
            key = (f'tenants/{protocol.tenant_id}/protocolos/{protocol.id}/documentos/'
                   f'{document_key}/v{version}/{uuid.uuid4().hex}{os.path.splitext(name)[1].lower()}')
            # Registrar antes do envio permite limpar também a resposta de rede incerta do PUT.
            self.keys.append((key, digest))
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=mime,
                                   Metadata={'sha256': digest, 'duplicacao-owner': self.owner}, IfNoneMatch='*')
            backend, stored = 's3', None
        else:
            key, backend, stored = f'{protocol.id}/{uuid.uuid4().hex}/{name}', 'database', data
        item = Anexo(tenant_id=protocol.tenant_id, protocolo_id=protocol.id, file_name=name,
                     storage_path=key, storage_backend=backend, file_hash=digest,
                     file_size=len(data), mime_type=mime, file_data=stored,
                     documento_chave=document_key, versao=version, enviado_por_id=current_user.id)
        db.session.add(item)
        return item

    def cleanup(self):
        for key, digest in self.keys:
            try:
                metadata = self.client.head_object(Bucket=self.bucket, Key=key).get('Metadata', {})
                if metadata.get('sha256') == digest and metadata.get('duplicacao-owner') == self.owner:
                    self.client.delete_object(Bucket=self.bucket, Key=key)
            except Exception:
                # Não ocultar a falha nem apagar fora do conjunto criado nesta operação.
                current_app.logger.warning('Compensação pendente de objeto de duplicação: %s', key)


def durable_result(tenant, key):
    # Uma conexão nova distingue commit rejeitado de commit confirmado com resposta perdida.
    with db.engine.begin() as connection:
        if connection.dialect.name == 'postgresql':
            connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        # A ausência só é conclusiva depois que a transação original liberar
        # o mesmo mutex. Antes disso, seu COMMIT ainda poderia estar em curso.
        connection.execute(select(Organizacao.id).where(
            Organizacao.id == tenant).with_for_update()).scalar_one()
        return connection.execute(select(DuplicacaoProtocolo.__table__).where(
            DuplicacaoProtocolo.tenant_id == tenant, DuplicacaoProtocolo.chave == key)).mappings().first()


def _replay(record, user, source, mode, digest):
    if (record.usuario_id != user or record.origem_id != source or record.modo != mode
            or record.conteudo_hash != digest):
        raise DuplicationConflict('Esta solicitação já foi usada com outros dados. Abra novamente a duplicação.')
    return record.novo_id


def execute_duplication(source_id, token, mode, values, uploads):
    from app import current_tenant_id, tenant_query, render_protocol_pdf
    tenant, user = current_tenant_id(), current_user.id
    try:
        context = serializer().loads(token, max_age=7200)
    except BadSignature:
        raise DuplicationConflict('O formulário expirou. Abra novamente a duplicação.')
    if (context.get('tenant'), context.get('user'), context.get('source')) != (tenant, user, source_id):
        abort(403)
    key = hashlib.sha256(token.encode()).hexdigest()
    digest = request_hash(values, mode, uploads)
    batch = UploadBatch()
    commit_started = False
    try:
        # Serializa a reserva e os replays pelo cliente. A origem é NOWAIT:
        # não esperamos por ela segurando a organização, pois emissores podem
        # segurar a origem e precisar da organização para gravar a auditoria.
        organization = Organizacao.query.filter_by(id=tenant, ativo=True).with_for_update().one()
        record = DuplicacaoProtocolo.query.filter_by(tenant_id=tenant, chave=key).first()
        if record:
            return _replay(record, user, source_id, mode, digest)
        source = tenant_query(Protocolo).filter_by(id=source_id).populate_existing().with_for_update(nowait=True).first_or_404()
        db.session.expire(source, ['autorizacoes'])
        if source.autorizacao_pendente:
            raise DuplicationConflict('O protocolo aguarda autorização. A duplicação poderá ser realizada após a decisão.')
        if source.numero != context['number']:
            raise DuplicationConflict('A numeração do protocolo mudou. Abra novamente a duplicação.')
        principal, additional = numbers(source.numero)
        if mode not in ('novo_a', 'origem_a'):
            raise DuplicationConflict('Escolha uma opção de numeração válida.')
        identity = number_identity(additional)
        # Inclui excluídos e a grafia antiga NNNN/AAAA-A, sem reservar -B automaticamente.
        candidates = tenant_query(Protocolo, include_deleted=True).filter(Protocolo.id != source.id).all()
        if any(number_identity(item.numero) in (identity, number_identity(principal)) for item in candidates):
            raise DuplicationConflict('A numeração principal ou -A já está reservada, inclusive por protocolo excluído.')
        if mode == 'origem_a':
            blocker = renumber_blocker(source)
            if blocker:
                raise DuplicationConflict(blocker)
            source.numero = additional
            # Libera o índice único antes de inserir o novo principal, na mesma transação.
            db.session.flush()
            documents = Anexo.query.filter_by(tenant_id=tenant, protocolo_id=source.id,
                                              documento_chave='documento-protocolo').all()
            if documents:
                version = max(item.versao for item in documents) + 1
                pdf = render_protocol_pdf(source)
                batch.attachment(source, f'protocolo_{additional.replace("/", "-")}_v{version}.pdf',
                                 pdf, 'application/pdf', 'documento-protocolo', version)
                db.session.add(HistoricoProtocolo(tenant_id=tenant, protocolo_id=source.id,
                    status=source.status, responsavel=current_user.login, usuario_id=user,
                    acao='DOCUMENTO_GERADO', observacao=f'Requerimento atualizado para {additional}; versão anterior preservada.'))
        new = Protocolo(tenant_id=tenant, numero=additional if mode == 'novo_a' else principal,
            **values, responsavel=current_user.login, criado_por_id=user,
            modalidade_abertura='presencial_protocolista', setor_atual_id=current_user.lotacao_id,
            status='PROTOCOLO GERADO')
        db.session.add(new)
        db.session.flush()
        for name, data, mime in uploads:
            batch.attachment(new, name, data, mime, f'anexo-{uuid.uuid4().hex}')
            db.session.add(HistoricoProtocolo(tenant_id=tenant, protocolo_id=new.id,
                status=new.status, responsavel=current_user.login, usuario_id=user,
                acao='ANEXO_ADICIONADO', observacao=f'Anexo adicionado: {name}.'))
        db.session.add(DuplicacaoProtocolo(tenant_id=tenant, chave=key, origem_id=source.id,
            novo_id=new.id, usuario_id=user, modo=mode, conteudo_hash=digest, numero_origem=principal))
        for protocol, action, note in ((source, 'EDICAO', (f'Numeração alterada de {principal} para {source.numero}. Novo protocolo: {new.numero}.' if mode == 'origem_a' else f'Novo protocolo {new.numero} criado a partir deste pedido.')),
                (new, 'CRIACAO', f'Protocolo {new.numero} criado a partir de {principal}.')):
            db.session.add(HistoricoProtocolo(tenant_id=tenant, protocolo_id=protocol.id,
                status=protocol.status, responsavel=current_user.login, usuario_id=user,
                acao=action, observacao=note))
        new_id = new.id
        commit_started = True
        db.session.commit()
        return new_id
    except Exception as exc:
        db.session.rollback()
        if commit_started:
            try:
                result = durable_result(tenant, key)
            except Exception:
                # Estado indeterminado: preservar arquivos até reconciliação/replay seguro.
                current_app.logger.exception('Resultado do commit da duplicação ainda não confirmado.')
                raise
            if result:
                if (result['usuario_id'], result['origem_id'], result['modo'], result['conteudo_hash']) == (user, source_id, mode, digest):
                    return result['novo_id']
                raise DuplicationConflict('A solicitação já foi concluída com outros dados.')
        batch.cleanup()
        if (isinstance(exc, OperationalError)
                and (getattr(exc.orig, 'pgcode', None) or getattr(exc.orig, 'sqlstate', None)) == '55P03'):
            raise DuplicationConflict('O protocolo está sendo atualizado. Aguarde a conclusão e tente novamente com este formulário.') from exc
        if isinstance(exc, IntegrityError):
            raise DuplicationConflict('A numeração foi usada por outra solicitação. Abra novamente a duplicação.') from exc
        raise


def handle_duplication(source_id):
    from app import current_tenant_id, tenant_query, validated_uploads
    if not (current_user.tipo == 'admin' or current_user.is_platform_admin):
        abort(403)
    tenant = current_tenant_id()
    if not tenant or (current_user.is_platform_admin and session.get('active_tenant_id') != tenant):
        abort(403)
    source = tenant_query(Protocolo).filter_by(id=source_id).first_or_404()
    form = DuplicarProtocoloForm()
    error, status = None, 200
    try:
        principal, additional = numbers(source.numero)
    except DuplicationConflict as exc:
        # Replays após o modo 2 ainda precisam alcançar o recibo durável.
        if request.method != 'POST':
            abort(409, description=str(exc))
        principal = additional = source.numero
    if request.method == 'GET':
        form.operacao.data = serializer().dumps({'tenant': tenant, 'user': current_user.id,
            'source': source.id, 'number': source.numero, 'nonce': secrets.token_hex(24)})
        form.data_solicitacao.data = source.data_solicitacao
    elif form.validate_on_submit():
        try:
            try:
                uploads = validated_uploads(request.files.getlist('anexos'))
            except ValueError as exc:
                raise DuplicationInputError(str(exc)) from exc
            values = {field: getattr(form, field).data for field in FIELDS}
            new_id = execute_duplication(source_id, form.operacao.data, form.modo.data, values, uploads)
            flash('Protocolo cadastrado com sucesso.', 'success')
            return redirect(url_for('detalhe_protocolo', protocolo_id=new_id))
        except DuplicationInputError as exc:
            error, status = str(exc), 400
        except DuplicationConflict as exc:
            error, status = str(exc), 409
        except Exception as exc:
            from werkzeug.exceptions import HTTPException
            if isinstance(exc, HTTPException):
                raise
            current_app.logger.exception('Não foi possível concluir a duplicação.')
            error, status = 'Não foi possível concluir o cadastro. Tente novamente com este formulário.', 503
    else:
        error, status = 'Confira os campos indicados antes de cadastrar.', 400
    preview = SimpleNamespace(**{field: (getattr(form, field).data if field in ('data_solicitacao', 'prazo_em') else (getattr(form, field).data or '')) for field in FIELDS},
        numero=additional if form.modo.data != 'origem_a' else principal, id=None)
    return render_template('duplicar_protocolo.html', form=form, protocolo=preview, origem=source,
        principal=principal, adicional=additional, bloqueio=renumber_blocker(source), erro=error), status
