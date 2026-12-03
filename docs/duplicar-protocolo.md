# Duplicar protocolo — desenvolvimento

Base: `8bd139b53b4fe5e55c79efb5a9697ac578647bef`. Branch: `codex/duplicar-protocolo-20261203`.

Disponível exclusivamente a administradores. O administrador geral precisa selecionar um cliente. A ação abre um pedido independente, com campos e anexos próprios. Somente a data documental é sugerida a partir da origem e continua editável. A tela e a revisão mostram os números atual e novo.

Opções: manter o atual principal e criar `NNNN-A/AAAA`; ou passar o atual para `NNNN-A/AAAA` e criar o novo principal. Não cria -B. Origens que já tenham sufixo A/RH ou número inválido são recusadas. Conflitos incluem excluídos, equivalentes sem zeros iniciais e o alias antigo `NNNN/AAAA-A`. Não muda a sequência normal.

O modo de renumeração preserva todos os dados de negócio da origem. Se houver PDF gerado não assinado, grava uma nova versão com o número -A; os bytes e versões antigas permanecem preservados. Emissões eletrônicas, documentos autenticados, despachos e autorizações formais da origem bloqueiam somente essa opção, pois o sistema atual não retifica suas referências imutáveis nesta operação. A opção de manter o principal continua disponível. Anexos comuns não são copiados nem reescritos.

## Esquema e implantação futura

Migração exclusivamente aditiva: nova tabela `duplicacoes_protocolos`, com cliente, chave única, origem, novo protocolo, operador, modo, hash dos dados/arquivos, número anterior e instante técnico. Nenhuma coluna/tabela existente é modificada. O bootstrap existente `db.create_all()` cria a tabela; alternativamente, em predeploy aprovado, `python duplication_schema.py` cria somente essa tabela, com checkfirst. A versão antiga ignora a tabela; rollback de código não exige apagá-la. **Nenhum DDL foi executado em produção nesta entrega.**

Aplicar o esquema antes de liberar a nova versão do web. Não apagar os recibos em rollback: são a garantia de replay e rastreabilidade. O vínculo entre os dois protocolos fica no recibo e na cadeia de auditoria; não simula o usuário histórico da origem.

## Integridade e armazenamento

O formulário tem CSRF e token assinado vinculado a cliente/administrador/origem/número. O recibo persiste modo e hash normalizado dos campos e arquivos. Replay idêntico devolve o resultado; dados diferentes rejeitam. A transação trava a organização para serializar reservas/replays e tenta travar a origem com NOWAIT, sem esperar por ela enquanto segura a organização. Se a origem estiver ocupada, faz rollback e responde 409 antes de mutações/uploads, permitindo repetir o mesmo formulário. A guarda geral de autorização delega somente esta rota ao seu próprio lock/validação; autorização pendente continua bloqueando a operação após a trava. Assim não cria ciclos com emissores (origem → organização) ou recebimento automático (organização → origem). Atualiza os dados após o lock, verifica conflitos e grava origem/novo/anexos/recibo/histórico conjuntamente.

Uploads são validados antes da mutação (20 MiB por arquivo, 30 MiB por requisição). Novos objetos S3 usam chave aleatória privada e PUT condicional; a compensação confere o marcador exclusivo desta operação antes de remover. Em falha de commit, uma conexão independente aguarda o mesmo lock da organização antes de procurar o recibo (timeout de 5 segundos no PostgreSQL). Ausência só é considerada depois da liberação desse lock. Se confirmado, preserva arquivos e devolve o resultado; se recusado, compensa objetos próprios. Se o banco também estiver indisponível e o resultado permanecer indeterminado, preserva objetos por segurança e registra pendência de reconciliação no log. Nunca apaga cegamente um objeto possivelmente referenciado.

## Verificações

`python -m pytest tests/test_protocol_duplication.py -q`: fluxos, dados próprios, permissões, tenant, CSRF, aliases/excluídos, replay, PDF versionado e falhas de validação/render/upload/commit.

`python tests/run_duplication_postgres.py`: integração exclusivamente com cluster efêmero localhost:65439, usuário duplication_test. Não usa variáveis/credenciais de produção. Verifica replay simultâneo, conflito entre tokens e ambas as ordens do lock de emissão/duplicação. O runner pressupõe cluster de teste vazio; não deve ser apontado para outro banco.

Limites: não trata uma origem já -A/RH como pedido para criar -B; não renumera documentação formal imutável; preserva objetos em resultado de commit indeterminado até reconciliação. Não há publicação ou validação no ambiente remoto nesta etapa.
