"""Validação isolada: apenas cluster efêmero localhost na porta de teste."""
import concurrent.futures
import json
import os
import re
import sys
import threading
import uuid
import time
from datetime import date
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ['DATABASE_URL']='postgresql://duplication_test@127.0.0.1:65439/postgres'
os.environ['SECRET_KEY']='local-duplication-integration-test'
from app import app, db, bcrypt, verify_audit_chain
from models import Organizacao, Usuario, Protocolo, DuplicacaoProtocolo, Anexo, HistoricoProtocolo

app.config.update(TESTING=True,WTF_CSRF_ENABLED=False)
results=[]
with app.app_context():
    assert db.engine.url.host=='127.0.0.1' and db.engine.url.port==65439
    db.create_all()
    org=Organizacao(nome='Synthetic concurrency',slug='concurrency-'+uuid.uuid4().hex)
    db.session.add(org);db.session.flush();tenant=org.id
    user=Usuario(tenant_id=tenant,nome='Test',nome_completo='Test Admin',login='test',
                 senha=bcrypt.generate_password_hash('test-password').decode(),tipo='admin')
    db.session.add(user);db.session.commit();uid=user.id;identity=user.get_id()

def client():
    c=app.test_client()
    with c.session_transaction() as s:
        s['_user_id']=identity;s['_fresh']=True;s['active_tenant_id']=tenant
    return c

def create(number):
    with app.app_context():
        p=Protocolo(tenant_id=tenant,numero=number,nome='Old',data_solicitacao=date(2026,7,30))
        db.session.add(p);db.session.commit();return p.id

def token(c,pid):
    page=c.get(f'/protocolo/{pid}/duplicar');assert page.status_code==200
    return re.search(r'name="operacao"[^>]*value="([^"]+)"',page.get_data(as_text=True)).group(1)

def post(c,pid,key,mode='novo_a'):
    return c.post(f'/protocolo/{pid}/duplicar',data={'operacao':key,'modo':mode,'nome':'New',
        'tipo_requerimento':'Request','data_solicitacao':'2026-07-30'})

# Dois envios simultâneos da mesma operação precisam devolver o mesmo recibo.
pid=create('0100/2026');c1,c2=client(),client();key=token(c1,pid);barrier=threading.Barrier(2)
def same(c):
    barrier.wait();r=post(c,pid,key,'origem_a');return r.status_code,r.location
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    values=list(pool.map(same,[c1,c2]))
assert values[0]==values[1] and values[0][0]==302,values
with app.app_context():
    assert DuplicacaoProtocolo.query.filter_by(origem_id=pid).count()==1
results.append({'case':'simultaneous_same_token_mode2','responses':[x[0] for x in values],'one_result':True})

# Tokens distintos disputando o mesmo par não podem criar -B ou dois principais.
pid=create('0101/2026');c1,c2=client(),client();keys=[token(c1,pid),token(c2,pid)];barrier=threading.Barrier(2)
def different(pair):
    c,key=pair;barrier.wait();return post(c,pid,key).status_code
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    values=list(pool.map(different,zip([c1,c2],keys)))
assert sorted(values)==[302,409],values
results.append({'case':'different_tokens_number_conflict','responses':sorted(values)})

# Um documento formal criado antes de liberar a linha deve ser visto após o lock.
pid=create('0102/2026');c=client();key=token(c,pid)
with app.app_context():
    source=Protocolo.query.filter_by(id=pid).with_for_update().one()
    db.session.add(Anexo(tenant_id=tenant,protocolo_id=pid,file_name='signed.pdf',storage_path='test',
        storage_backend='database',file_data=b'signed',file_hash='a'*64,file_size=6,mime_type='application/pdf',
        documento_chave='protocolo-autenticado',versao=1))
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(post,c,pid,key,'origem_a')
        response=future.result(timeout=5)
        assert response.status_code==409
        # A tentativa NOWAIT já desfez a transação e liberou a organização;
        # o emissor ainda segura a origem e dispara agora a auditoria real.
        db.session.add(HistoricoProtocolo(tenant_id=tenant,protocolo_id=pid,
            usuario_id=uid,acao='EMISSAO_TESTE',status=source.status,
            responsavel='test',observacao='Documento de teste preservado.'))
        db.session.flush()
        db.session.commit()
assert response.status_code==409
with app.app_context():assert db.session.get(Protocolo,pid).numero=='0102/2026'
results.append({'case':'signature_commits_before_duplication_lock','response':409,'source_unchanged':True,'real_audit_hook':True})

# Na ordem inversa, o emissor que trava a origem vê a numeração já renumerada.
pid=create('0103/2026');c=client();key=token(c,pid)
assert post(c,pid,key,'origem_a').status_code==302
with app.app_context():
    source=Protocolo.query.filter_by(id=pid).with_for_update().populate_existing().one()
    assert source.numero=='0103-A/2026'
    assert verify_audit_chain(tenant)[0]
    db.session.rollback()
results.append({'case':'issuer_lock_after_duplication','observed_number':'0103-A/2026','audit_chain_valid':True})
# Configuração/recebimento real segura organização e depois trava a origem remota.
from protocol_receipts import receive_pending_without_signature
pid_remote=create('0104/2026');c=client();key_remote=token(c,pid_remote)
with app.app_context():
    remote=db.session.get(Protocolo,pid_remote)
    remote.modalidade_abertura='remota_requerente';remote.status='AGUARDANDO RECEBIMENTO'
    db.session.commit()  # A configuração começa SEM segurar a origem.
with app.app_context():
    org=Organizacao.query.filter_by(id=tenant).with_for_update().one()
    org.emissao_eletronica_protocolista_enabled=False
    db.session.flush()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(post,c,pid_remote,key_remote);time.sleep(.25)
        assert not future.done()
        assert receive_pending_without_signature(org)==1
        db.session.flush()  # Inclui HistoricoProtocolo e hook real da auditoria.
        db.session.commit();response=future.result(timeout=10)
    assert response.status_code==302
    db.session.expire_all()
    assert db.session.get(Protocolo,pid_remote).status=='RECEBIDO'
    assert verify_audit_chain(tenant)[0]
results.append({'case':'capability_auto_receipt_org_then_source','response':302,'real_receipt_function':True,'real_audit_hook':True})

# Uma autorização criada sob o lock da origem mantém o POST bloqueado após commit.
from models import AutorizacaoProtocolo
pid_pending=create('0105/2026');c=client();key_pending=token(c,pid_pending)
with app.app_context():
    pending_source=Protocolo.query.filter_by(id=pid_pending).with_for_update().one()
    db.session.add(AutorizacaoProtocolo(tenant_id=tenant,protocolo_id=pid_pending,
        solicitado_por_id=uid,autorizador_id=uid,envio_token=uuid.uuid4().hex,resumo='Synthetic pending'))
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(post,c,pid_pending,key_pending)
        assert future.result(timeout=5).status_code==409
        db.session.add(HistoricoProtocolo(tenant_id=tenant,protocolo_id=pid_pending,
            usuario_id=uid,acao='AUTORIZACAO_SOLICITADA',status=pending_source.status,
            responsavel='test',observacao='Autorização sintética pendente.'))
        db.session.flush();db.session.commit()
response=post(c,pid_pending,key_pending)
assert response.status_code==409 and 'aguarda autorização' in response.get_data(as_text=True)
with app.app_context():assert DuplicacaoProtocolo.query.filter_by(origem_id=pid_pending).count()==0
results.append({'case':'concurrent_pending_authorization','during_lock':409,'after_commit':409,'no_result_created':True})

# Reconciliação não pode concluir ausência enquanto o COMMIT original estiver aberto.
from sqlalchemy import select
from protocol_duplication import durable_result
with app.app_context():
    connection=db.engine.connect();transaction=connection.begin()
    connection.execute(select(Organizacao.id).where(Organizacao.id==tenant).with_for_update())
    new_id=connection.execute(Protocolo.__table__.insert().values(tenant_id=tenant,
        numero='1999-A/2026',nome='Synthetic reconciliation').returning(Protocolo.id)).scalar_one()
    receipt_key=uuid.uuid4().hex
    connection.execute(DuplicacaoProtocolo.__table__.insert().values(tenant_id=tenant,chave=receipt_key,
        origem_id=pid,novo_id=new_id,usuario_id=uid,modo='novo_a',conteudo_hash='a'*64,numero_origem='1999/2026'))
    def reconcile():
        with app.app_context():return durable_result(tenant,receipt_key)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(reconcile);time.sleep(.25)
        assert not future.done(), 'Reconciliação decidiu antes da transação original terminar'
        transaction.commit();record=future.result(timeout=10)
        assert record['novo_id']==new_id
    connection.close()
results.append({'case':'reconciliation_waits_for_original_commit','waited':True,'committed_receipt_found':True})
print(json.dumps({'database':'ephemeral_local_postgresql17','production_access':False,'results':results},indent=2))
with app.app_context():db.session.remove();db.engine.dispose()
