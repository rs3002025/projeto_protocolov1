import io
import re
from datetime import date, datetime
from unittest.mock import patch

import pytest
import test_multitenancy as base
from app import app, db, verify_audit_chain
from models import (Protocolo, Usuario, Anexo, DuplicacaoProtocolo, HistoricoProtocolo,
                    EmissaoEletronica, Organizacao, DespachoProtocolo)
from protocol_duplication import numbers, number_identity


@pytest.fixture(autouse=True)
def database():
    base.setup_module()
    yield
    with app.app_context():
        db.session.remove()


def client_for(role='admin', tenant='cliente-a'):
    client = app.test_client()
    base.login(client, tenant)
    if role != 'admin':
        with app.app_context():
            user = Usuario.query.filter_by(tenant_id=1, login='admin').one()
            user.tipo = role
            db.session.commit()
    return client


def token(client, source=1):
    page = client.get(f'/protocolo/{source}/duplicar')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    return re.search(r'name="operacao"[^>]*value="([^"]+)"', html).group(1)


def payload(operation, mode='novo_a', **extra):
    return dict(operacao=operation, modo=mode, nome='Novo requerente',
                tipo_requerimento='Novo pedido', data_solicitacao='2026-07-30', **extra)


def source_snapshot():
    with app.app_context():
        item=db.session.get(Protocolo,1)
        return {col.name:getattr(item,col.name) for col in Protocolo.__table__.columns}


def test_open_cancel_and_blank_form_do_not_mutate():
    client=client_for(); before=source_snapshot()
    html=client.get('/protocolo/1/duplicar').get_data(as_text=True)
    assert 'Duplicar protocolo 0001/2026' in html
    assert 'Dado exclusivo A' not in html
    assert 'value="None"' not in html
    assert 'imprimirDuplicacaoBtn' not in html
    assert 'duplicationReviewNumbers' in html
    assert source_snapshot()==before
    with app.app_context():
        assert DuplicacaoProtocolo.query.count()==0
        assert Protocolo.query.count()==2


@pytest.mark.parametrize('mode', ['novo_a','origem_a'])
def test_both_modes_own_data_attachment_audit_and_normal_sequence(mode):
    client=client_for(); before=source_snapshot(); operation=token(client)
    with app.app_context():
        source=db.session.get(Protocolo,1)
        source.status='CONCLUÍDO';source.finalizado_em=datetime(2026,7,31)
        db.session.add(Anexo(tenant_id=1,protocolo_id=1,file_name='old.txt',file_size=3,mime_type='text/plain',storage_path='old',
            storage_backend='database',file_data=b'old',file_hash='cba06b5736faf67e54b07b561eae94395e774c517a7d910a54369e1263ccfbd4',documento_chave='old',versao=1))
        db.session.commit()
    response=client.post('/protocolo/1/duplicar',data=payload(operation,mode,
        anexos=(io.BytesIO(b'new attachment'),'new.txt')),content_type='multipart/form-data')
    assert response.status_code==302
    with app.app_context():
        receipt=DuplicacaoProtocolo.query.one();new=db.session.get(Protocolo,receipt.novo_id);old=db.session.get(Protocolo,1)
        assert new.numero==('0001-A/2026' if mode=='novo_a' else '0001/2026')
        assert old.numero==('0001/2026' if mode=='novo_a' else '0001-A/2026')
        assert old.status=='CONCLUÍDO' and old.finalizado_em==datetime(2026,7,31)
        assert new.nome=='Novo requerente' and new.matricula in ('',None)
        assert new.status=='PROTOCOLO GERADO' and new.finalizado_em is None and new.resultado_final is None
        assert new.data_solicitacao==date(2026,7,30) and new.data_envio.date()==datetime.now().date()
        assert len(new.anexos)==1 and new.anexos[0].file_data==b'new attachment'
        assert len(old.anexos)==1 and old.anexos[0].file_data==b'old'
        assert not new.movimentacoes and not new.emissoes_eletronicas and not new.despachos
        assert verify_audit_chain(1)[0]
        if mode=='origem_a':assert 'de 0001/2026 para 0001-A/2026' in old.historico[-1].observacao
        else:assert 'Novo protocolo 0001-A/2026' in old.historico[-1].observacao
        from app import gerar_proximo_numero_protocolo
        with app.test_request_context('/'):
            from flask_login import login_user
            login_user(Usuario.query.filter_by(tenant_id=1,login='admin').one())
            assert gerar_proximo_numero_protocolo()=='0002/2026'
            db.session.rollback()


@pytest.mark.parametrize('role',['protocolista','consulta','tramitador','autorizador','requerente'])
def test_non_admin_get_post_forbidden(role):
    client=client_for(role)
    assert client.get('/protocolo/1/duplicar').status_code==403
    assert client.post('/protocolo/1/duplicar',data=payload('forged')).status_code==403


def test_tenant_source_and_token_tampering():
    client=client_for(); operation=token(client)
    assert client.get('/protocolo/2/duplicar').status_code==404
    assert client.post('/protocolo/2/duplicar',data=payload(operation)).status_code==404
    assert client.post('/protocolo/1/duplicar',data=payload(operation+'x')).status_code==409
    other=client_for(tenant='cliente-b')
    assert other.post('/protocolo/2/duplicar',data=payload(operation)).status_code==403


@pytest.mark.parametrize('number',['0001-A/2026','0001/2026-A','1-A/2026'])
@pytest.mark.parametrize('deleted',[False,True])
def test_conflict_alias_including_deleted(number,deleted):
    client=client_for(); operation=token(client);before=source_snapshot()
    with app.app_context():
        db.session.add(Protocolo(tenant_id=1,numero=number,nome='Reserved',
            excluido_em=datetime.now() if deleted else None))
        db.session.commit()
    assert client.post('/protocolo/1/duplicar',data=payload(operation,'origem_a')).status_code==409
    assert source_snapshot()==before
    with app.app_context():assert not DuplicacaoProtocolo.query.first()


def test_validation_upload_and_csrf_no_mutation():
    client=client_for();operation=token(client);before=source_snapshot()
    data=payload(operation);data['nome']=''
    assert client.post('/protocolo/1/duplicar',data=data).status_code==400
    with patch('app.validated_uploads',side_effect=ValueError('upload invalid')):
        assert client.post('/protocolo/1/duplicar',data=payload(operation,'origem_a')).status_code==400
    app.config['WTF_CSRF_ENABLED']=True
    try:
        assert client.post('/protocolo/1/duplicar',data=payload(operation)).status_code==400
    finally:app.config['WTF_CSRF_ENABLED']=False
    assert source_snapshot()==before


@pytest.mark.parametrize('mode',['novo_a','origem_a'])
def test_replay_identical_and_changed_payload(mode):
    client=client_for();operation=token(client)
    first=client.post('/protocolo/1/duplicar',data=payload(operation,mode))
    second=client.post('/protocolo/1/duplicar',data=payload(operation,mode))
    assert first.status_code==second.status_code==302
    assert first.location==second.location
    different=payload(operation,mode);different['nome']='Different'
    assert client.post('/protocolo/1/duplicar',data=different).status_code==409
    with app.app_context():assert DuplicacaoProtocolo.query.count()==1


def test_mode2_unsigned_new_version_preserves_bytes():
    client=client_for();operation=token(client)
    with app.app_context():
        db.session.add(Anexo(tenant_id=1,protocolo_id=1,file_name='old.pdf',file_size=3,mime_type='application/pdf',file_hash='a'*64,storage_path='old',storage_backend='database',
            file_data=b'old original',documento_chave='documento-protocolo',versao=1))
        db.session.commit()
    with patch('app.render_protocol_pdf',side_effect=lambda p:b'new '+p.numero.encode()):
        assert client.post('/protocolo/1/duplicar',data=payload(operation,'origem_a')).status_code==302
    with app.app_context():
        docs=Anexo.query.filter_by(protocolo_id=1).order_by(Anexo.versao).all()
        assert len(docs)==2 and docs[0].file_data==b'old original'
        assert docs[1].versao==2 and docs[1].file_data==b'new 0001-A/2026'


def test_render_failure_rolls_back_number_and_creation():
    client=client_for();operation=token(client);before=source_snapshot()
    with app.app_context():
        db.session.add(Anexo(tenant_id=1,protocolo_id=1,file_name='old.pdf',file_size=3,mime_type='application/pdf',file_hash='a'*64,storage_path='old',storage_backend='database',
            file_data=b'old',documento_chave='documento-protocolo',versao=1));db.session.commit()
    with patch('app.render_protocol_pdf',side_effect=RuntimeError('render failure')):
        assert client.post('/protocolo/1/duplicar',data=payload(operation,'origem_a')).status_code==503
    assert source_snapshot()==before
    with app.app_context():assert Protocolo.query.count()==2 and Anexo.query.count()==1


def test_signed_mode2_blocked_mode1_allowed():
    client=client_for();operation=token(client)
    with app.app_context():
        db.session.add(Anexo(tenant_id=1,protocolo_id=1,file_name='signed.pdf',file_size=6,mime_type='application/pdf',file_hash='b'*64,storage_path='signed',storage_backend='database',
            file_data=b'signed',documento_chave='protocolo-autenticado',versao=1));db.session.commit()
    assert client.post('/protocolo/1/duplicar',data=payload(operation,'origem_a')).status_code==409
    assert client.post('/protocolo/1/duplicar',data=payload(operation)).status_code==302


def test_s3_failure_compensates_only_owned_keys():
    client=client_for();operation=token(client);before=source_snapshot()
    class S3:
        def __init__(self):self.objects={};self.deleted=[]
        def put_object(self,**kw):
            self.objects[kw['Key']]=kw
            raise OSError('network response lost')
        def head_object(self,**kw):return {'Metadata':self.objects[kw['Key']]['Metadata']}
        def delete_object(self,**kw):self.deleted.append(kw['Key'])
    bucket=S3()
    with patch('app.bucket_client',return_value=bucket),patch.dict('os.environ',{'AWS_S3_BUCKET_NAME':'private-test'}):
        result=client.post('/protocolo/1/duplicar',data=payload(operation,'origem_a',
            anexos=(io.BytesIO(b'new'),'new.txt')),content_type='multipart/form-data')
    assert result.status_code==503
    assert len(bucket.deleted)==1 and bucket.deleted==list(bucket.objects)
    assert source_snapshot()==before


def test_commit_lost_response_returns_durable_result_without_cleanup():
    client=client_for();operation=token(client)
    with app.app_context():
        actual=db.session.commit
        def committed_then_failed():actual();raise OSError('response lost')
        with patch.object(db.session,'commit',side_effect=committed_then_failed),patch('protocol_duplication.UploadBatch.cleanup') as cleanup:
            response=client.post('/protocolo/1/duplicar',data=payload(operation))
        assert response.status_code==302
        assert not cleanup.called
        assert DuplicacaoProtocolo.query.count()==1


def test_commit_rejected_rolls_back_and_cleans():
    client=client_for();operation=token(client);before=source_snapshot()
    with app.app_context(),patch.object(db.session,'commit',side_effect=RuntimeError('rejected')),patch('protocol_duplication.UploadBatch.cleanup') as cleanup:
        assert client.post('/protocolo/1/duplicar',data=payload(operation,'origem_a')).status_code==503
        assert cleanup.called
    assert source_snapshot()==before


def test_commit_unknown_preserves_objects_for_reconciliation():
    client=client_for();operation=token(client)
    with app.app_context(),patch.object(db.session,'commit',side_effect=RuntimeError('uncertain')),patch('protocol_duplication.durable_result',side_effect=OSError('DB unavailable')),patch('protocol_duplication.UploadBatch.cleanup') as cleanup:
        assert client.post('/protocolo/1/duplicar',data=payload(operation)).status_code==503
        assert not cleanup.called


def test_number_parser_no_rh_or_b_creation():
    assert numbers('1457/2026')==('1457/2026','1457-A/2026')
    assert number_identity('1457/2026-A')==number_identity('1457-A/2026')
    for number in ['1457-A/2026','1457/2026-RH','invalid']:
        with pytest.raises(ValueError):numbers(number)


def teardown_module():
    base.teardown_module()


def test_platform_admin_requires_selection_and_scopes_selected_client():
    client=client_for()
    with app.app_context():
        admin=Usuario.query.filter_by(tenant_id=1,login='admin').one()
        admin.is_platform_admin=True;db.session.commit()
    with client.session_transaction() as session:session.pop('active_tenant_id',None)
    assert client.get('/protocolo/1/duplicar').status_code==302
    with client.session_transaction() as session:session['active_tenant_id']=2
    assert client.get('/protocolo/1/duplicar').status_code==404
    assert client.get('/protocolo/2/duplicar').status_code==200


def test_replay_changed_file_rejected():
    client=client_for();operation=token(client)
    def send(content):return client.post('/protocolo/1/duplicar',data=payload(operation,
        anexos=(io.BytesIO(content),'request.txt')),content_type='multipart/form-data')
    assert send(b'first').status_code==302
    assert send(b'first').status_code==302
    assert send(b'changed').status_code==409


def test_additive_schema_is_idempotent_and_preserves_existing_rows():
    from duplication_schema import upgrade
    with app.app_context():
        before=Protocolo.query.count()
        with db.engine.begin() as connection:
            upgrade(connection);upgrade(connection)
        assert Protocolo.query.count()==before


def test_invalid_file_feedback_is_actionable_and_does_not_change_source():
    client=client_for();operation=token(client);before=source_snapshot()
    response=client.post('/protocolo/1/duplicar',data=payload(operation,'origem_a',
        anexos=(io.BytesIO(b'not a PDF'),'bad.pdf')),content_type='multipart/form-data')
    assert response.status_code==400
    assert 'Tente novamente com este formulário' not in response.get_data(as_text=True)
    assert source_snapshot()==before


def test_postgres_nowait_is_explicit_on_source_lock():
    import inspect
    from sqlalchemy import select
    from sqlalchemy.dialects import postgresql
    from protocol_duplication import execute_duplication
    sql=str(select(Protocolo).where(Protocolo.id==1).with_for_update(nowait=True).compile(dialect=postgresql.dialect()))
    assert sql.endswith('FOR UPDATE NOWAIT')
    implementation=inspect.getsource(execute_duplication)
    assert '.with_for_update(nowait=True)' in implementation
    assert "== '55P03'" in implementation


@pytest.mark.parametrize('mode',['novo_a','origem_a'])
def test_pending_authorization_get_is_readonly_post_is_blocked(mode):
    from models import AutorizacaoProtocolo
    client=client_for();operation=token(client);before=source_snapshot()
    with app.app_context():
        admin=Usuario.query.filter_by(tenant_id=1,login='admin').one()
        db.session.add(AutorizacaoProtocolo(tenant_id=1,protocolo_id=1,
            solicitado_por_id=admin.id,autorizador_id=admin.id,envio_token='pending-test',
            resumo='Synthetic pending authorization'))
        db.session.commit()
    assert client.get('/protocolo/1/duplicar').status_code==200
    response=client.post('/protocolo/1/duplicar',data=payload(operation,mode,
        anexos=(io.BytesIO(b'new'),'new.txt')),content_type='multipart/form-data')
    assert response.status_code==409
    assert 'aguarda autorização' in response.get_data(as_text=True)
    assert source_snapshot()==before
    with app.app_context():
        assert Protocolo.query.count()==2 and Anexo.query.count()==0
        assert DuplicacaoProtocolo.query.count()==0
