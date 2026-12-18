from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from uuid import UUID, uuid4


LOGGER = logging.getLogger("frs.central.identity")
AUDIT_CALLBACK = Callable[[dict[str, Any]], None]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PUBLIC_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]+$")
_HMAC_RE = re.compile(r"^hmac-sha256:[0-9a-f]{64}$")


class IdentityProvisioningError(RuntimeError):
    """Falha controlada no provisionamento ou na validação da identidade."""


class IdentityConfigurationError(IdentityProvisioningError):
    """Configuração obrigatória do backend ausente ou inválida."""


class IdentityValidationError(IdentityProvisioningError):
    """Dados ou estado da identidade não permitidos."""


class IdentityConflictError(IdentityProvisioningError):
    """A identidade já existe com vínculo ou credencial diferentes."""


@dataclass(frozen=True)
class ProtectedIdentity:
    oficina_id: str
    instalacao_id: str
    dispositivo_id: str
    versao_sessao: int


class IdentityProvisioningService:
    """Provisiona e valida identidades usando um cliente Supabase administrativo."""

    def __init__(
        self,
        client: Any,
        *,
        hmac_secret: str | bytes | None = None,
        audit_callback: AUDIT_CALLBACK | None = None,
    ) -> None:
        self._client = client
        secret = (
            hmac_secret
            if hmac_secret is not None
            else os.getenv("OFP_IDENTITY_HMAC_SECRET", "")
        )
        if isinstance(secret, str):
            secret_bytes = secret.encode("utf-8")
        elif isinstance(secret, bytes):
            secret_bytes = secret
        else:
            secret_bytes = b""
        if not secret_bytes:
            raise IdentityConfigurationError(
                "OFP_IDENTITY_HMAC_SECRET não configurado no backend."
            )
        self._hmac_secret = secret_bytes
        self._audit_callback = audit_callback or self._log_audit

    @staticmethod
    def from_environment(client: Any) -> "IdentityProvisioningService":
        return IdentityProvisioningService(client)

    def provisionar_oficina(
        self,
        *,
        nome: str,
        documento: str | None,
        email: str | None,
        fuso_horario: str = "America/Sao_Paulo",
        actor: str,
    ) -> dict[str, Any]:
        actor_normalizado = self._texto_obrigatorio(
            actor, "Ator da auditoria"
        )
        nome_normalizado = self._texto_obrigatorio(nome, "Nome da oficina")
        if len(nome_normalizado) > 200:
            raise IdentityValidationError("Nome da oficina excede 200 caracteres.")
        documento_normalizado = self._normalizar_documento(documento)
        email_normalizado = self._normalizar_email(email)
        if not documento_normalizado and not email_normalizado:
            raise IdentityValidationError(
                "Provisionamento central exige documento ou e-mail autenticado."
            )
        fuso_normalizado = self._texto_obrigatorio(
            fuso_horario, "Fuso horário"
        )

        existente = None
        if documento_normalizado:
            existente = self._primeiro(
                "oficinas",
                documento_normalizado=documento_normalizado,
            )
            if existente:
                if existente.get("excluido_em"):
                    raise IdentityValidationError(
                        "Documento pertence a uma oficina excluída."
                    )
                self._exigir_estado(existente, "ATIVA", "Oficina")
                if (
                    str(existente.get("nome") or "").strip()
                    != nome_normalizado
                    or self._normalizar_email(existente.get("email"))
                    != email_normalizado
                ):
                    raise IdentityConflictError(
                        "O documento já pertence a uma oficina diferente."
                    )
                self._auditar(
                    "oficina_provisionamento_idempotente",
                    actor_normalizado,
                    oficina_id=existente.get("id"),
                )
                return existente
        elif email_normalizado:
            existente = self._primeiro(
                "oficinas",
                email=email_normalizado,
            )
            if existente:
                if existente.get("excluido_em"):
                    raise IdentityValidationError(
                        "E-mail pertence a uma oficina excluída."
                    )
                self._exigir_estado(existente, "ATIVA", "Oficina")
                if str(existente.get("nome") or "").strip() != nome_normalizado:
                    raise IdentityConflictError(
                        "O e-mail já pertence a outra oficina."
                    )
                self._auditar(
                    "oficina_provisionamento_idempotente",
                    actor_normalizado,
                    oficina_id=existente.get("id"),
                )
                return existente

        dados = {
            "id": str(uuid4()),
            "nome": nome_normalizado,
            "documento": (
                str(documento or "").strip() if documento is not None else None
            ),
            "email": email_normalizado,
            "status": "ATIVA",
            "fuso_horario": fuso_normalizado,
        }
        oficina = self._inserir_ou_resolver(
            "oficinas",
            dados,
            filtros={
                (
                    "documento_normalizado"
                    if documento_normalizado
                    else "email"
                ): (
                    documento_normalizado
                    if documento_normalizado
                    else email_normalizado
                )
            }
            if documento_normalizado or email_normalizado
            else {},
            campos_esperados={
                "nome": nome_normalizado,
                "email": email_normalizado,
                "status": "ATIVA",
            },
            mensagem_conflito="Não foi possível criar a oficina sem duplicidade.",
        )
        self._auditar(
            "oficina_provisionada",
            actor_normalizado,
            oficina_id=oficina.get("id"),
        )
        return oficina

    def provisionar_instalacao(
        self,
        *,
        oficina_id: str,
        credencial_instalacao: str,
        identificador_publico: str | None = None,
        apelido: str | None = None,
        actor: str,
    ) -> dict[str, Any]:
        actor_normalizado = self._texto_obrigatorio(
            actor, "Ator da auditoria"
        )
        oficina_id_normalizado = self._uuid(obter=oficina_id, campo="oficina_id")
        oficina = self._obter_oficina(oficina_id_normalizado)
        self._exigir_estado(oficina, "ATIVA", "Oficina")

        publico = (
            self._normalizar_identificador_publico(identificador_publico)
            if identificador_publico
            else f"inst-{uuid4().hex}"
        )
        hash_credencial = self._hash_hmac(
            credencial_instalacao, finalidade="instalacao"
        )

        existente_publico = self._primeiro(
            "instalacoes",
            oficina_id=oficina_id_normalizado,
            identificador_publico=publico,
        )
        if existente_publico:
            self._exigir_estado(existente_publico, "ATIVA", "Instalação")
            if not hmac.compare_digest(
                str(existente_publico.get("credencial_instalacao_hash") or ""),
                hash_credencial,
            ):
                raise IdentityConflictError(
                    "O identificador público já pertence a outra credencial."
                )
            self._auditar(
                "instalacao_provisionamento_idempotente",
                actor_normalizado,
                oficina_id=oficina_id_normalizado,
                instalacao_id=existente_publico.get("id"),
            )
            return existente_publico

        existente_hash = self._primeiro(
            "instalacoes",
            credencial_instalacao_hash=hash_credencial,
        )
        if existente_hash:
            raise IdentityConflictError(
                "A credencial de instalação já está vinculada."
            )

        dados = {
            "id": str(uuid4()),
            "oficina_id": oficina_id_normalizado,
            "identificador_publico": publico,
            "credencial_instalacao_hash": hash_credencial,
            "apelido": self._texto_opcional_limitado(
                apelido, limite=120, campo="Apelido"
            ),
            "status": "ATIVA",
        }
        instalacao = self._inserir_ou_resolver(
            "instalacoes",
            dados,
            filtros={
                "oficina_id": oficina_id_normalizado,
                "identificador_publico": publico,
            },
            campos_esperados={
                "oficina_id": oficina_id_normalizado,
                "identificador_publico": publico,
                "credencial_instalacao_hash": hash_credencial,
                "status": "ATIVA",
            },
            mensagem_conflito="Não foi possível criar a instalação sem duplicidade.",
        )
        self._auditar(
            "instalacao_provisionada",
            actor_normalizado,
            oficina_id=oficina_id_normalizado,
            instalacao_id=instalacao.get("id"),
        )
        return instalacao

    def emitir_credencial_instalacao(
        self,
        *,
        oficina_id: str,
        identificador_publico: str | None = None,
        apelido: str | None = None,
        actor: str,
    ) -> dict[str, Any]:
        """Cria instalação e devolve a credencial uma única vez."""
        credencial = "frs-inst-" + secrets.token_urlsafe(32)
        instalacao = self.provisionar_instalacao(
            oficina_id=oficina_id,
            credencial_instalacao=credencial,
            identificador_publico=identificador_publico,
            apelido=apelido,
            actor=actor,
        )
        return {
            "instalacao": instalacao,
            "credencial_instalacao": credencial,
        }

    def provisionar_dispositivo(
        self,
        *,
        instalacao_id: str,
        identificacao_tecnica: str,
        nome_dispositivo: str | None = None,
        actor: str,
    ) -> dict[str, Any]:
        actor_normalizado = self._texto_obrigatorio(
            actor, "Ator da auditoria"
        )
        instalacao_id_normalizado = self._uuid(
            obter=instalacao_id, campo="instalacao_id"
        )
        instalacao = self._obter_instalacao(instalacao_id_normalizado)
        self._exigir_estado(instalacao, "ATIVA", "Instalação")
        hash_tecnico = self._hash_hmac(
            identificacao_tecnica, finalidade="dispositivo"
        )

        existente = self._primeiro(
            "dispositivos",
            instalacao_id=instalacao_id_normalizado,
            identificacao_tecnica_hash=hash_tecnico,
            status="ATIVO",
        )
        if existente:
            self._auditar(
                "dispositivo_provisionamento_idempotente",
                actor_normalizado,
                oficina_id=instalacao.get("oficina_id"),
                instalacao_id=instalacao_id_normalizado,
                dispositivo_id=existente.get("id"),
            )
            return existente

        dados = {
            "id": str(uuid4()),
            "instalacao_id": instalacao_id_normalizado,
            "identificacao_tecnica_hash": hash_tecnico,
            "nome_dispositivo": self._texto_opcional_limitado(
                nome_dispositivo, limite=150, campo="Nome do dispositivo"
            ),
            "familia_sessao_id": str(uuid4()),
            "versao_sessao": 1,
            "status": "ATIVO",
        }
        dispositivo = self._inserir_ou_resolver(
            "dispositivos",
            dados,
            filtros={
                "instalacao_id": instalacao_id_normalizado,
                "identificacao_tecnica_hash": hash_tecnico,
                "status": "ATIVO",
            },
            campos_esperados={
                "instalacao_id": instalacao_id_normalizado,
                "identificacao_tecnica_hash": hash_tecnico,
                "status": "ATIVO",
            },
            mensagem_conflito=(
                "Já existe um dispositivo ativo para este identificador."
            ),
        )
        self._auditar(
            "dispositivo_provisionado",
            actor_normalizado,
            oficina_id=instalacao.get("oficina_id"),
            instalacao_id=instalacao_id_normalizado,
            dispositivo_id=dispositivo.get("id"),
        )
        return dispositivo

    def validar_identidade_protegida(
        self,
        *,
        identificador_publico: str,
        credencial_instalacao: str,
        identificacao_tecnica: str,
        versao_sessao: int,
    ) -> ProtectedIdentity:
        publico = self._normalizar_identificador_publico(identificador_publico)
        hash_credencial = self._hash_hmac(
            credencial_instalacao, finalidade="instalacao"
        )
        instalacao = self._primeiro(
            "instalacoes",
            identificador_publico=publico,
            credencial_instalacao_hash=hash_credencial,
        )
        if not instalacao:
            raise IdentityValidationError(
                "Instalação ou credencial inválida."
            )
        self._exigir_estado(instalacao, "ATIVA", "Instalação")

        oficina = self._obter_oficina(
            self._uuid(instalacao.get("oficina_id"), "oficina_id")
        )
        self._exigir_estado(oficina, "ATIVA", "Oficina")

        hash_tecnico = self._hash_hmac(
            identificacao_tecnica, finalidade="dispositivo"
        )
        dispositivo = self._primeiro(
            "dispositivos",
            instalacao_id=instalacao.get("id"),
            identificacao_tecnica_hash=hash_tecnico,
            status="ATIVO",
        )
        if not dispositivo:
            raise IdentityValidationError("Dispositivo não autorizado ou revogado.")
        try:
            versao_informada = int(versao_sessao)
            versao_persistida = int(dispositivo.get("versao_sessao") or 0)
        except (TypeError, ValueError) as exc:
            raise IdentityValidationError("Versão de sessão inválida.") from exc
        if versao_informada < 1 or versao_persistida != versao_informada:
            raise IdentityValidationError("Sessão do dispositivo desatualizada.")

        return ProtectedIdentity(
            oficina_id=str(oficina["id"]),
            instalacao_id=str(instalacao["id"]),
            dispositivo_id=str(dispositivo["id"]),
            versao_sessao=versao_persistida,
        )

    def autenticar_primeiro_dispositivo(
        self,
        *,
        identificador_publico: str,
        credencial_instalacao: str,
        identificacao_tecnica: str,
        versao_sessao: int,
    ) -> ProtectedIdentity:
        """Autentica instalação e registra o dispositivo apenas no primeiro acesso."""
        publico = self._normalizar_identificador_publico(identificador_publico)
        hash_credencial = self._hash_hmac(
            credencial_instalacao, finalidade="instalacao"
        )
        instalacao = self._primeiro(
            "instalacoes",
            identificador_publico=publico,
            credencial_instalacao_hash=hash_credencial,
        )
        if not instalacao:
            raise IdentityValidationError(
                "Instalação ou credencial inválida."
            )
        self._exigir_estado(instalacao, "ATIVA", "Instalação")
        oficina = self._obter_oficina(
            self._uuid(instalacao.get("oficina_id"), "oficina_id")
        )
        self._exigir_estado(oficina, "ATIVA", "Oficina")

        hash_tecnico = self._hash_hmac(
            identificacao_tecnica, finalidade="dispositivo"
        )
        dispositivo_ativo = self._primeiro(
            "dispositivos",
            instalacao_id=instalacao.get("id"),
            identificacao_tecnica_hash=hash_tecnico,
            status="ATIVO",
        )
        if dispositivo_ativo:
            try:
                if int(dispositivo_ativo.get("versao_sessao") or 0) != int(
                    versao_sessao
                ):
                    raise IdentityValidationError(
                        "Sessão do dispositivo desatualizada."
                    )
            except (TypeError, ValueError) as exc:
                raise IdentityValidationError(
                    "Versão de sessão inválida."
                ) from exc
            return ProtectedIdentity(
                oficina_id=str(oficina["id"]),
                instalacao_id=str(instalacao["id"]),
                dispositivo_id=str(dispositivo_ativo["id"]),
                versao_sessao=int(dispositivo_ativo["versao_sessao"]),
            )

        historico = self._primeiro(
            "dispositivos",
            instalacao_id=instalacao.get("id"),
            identificacao_tecnica_hash=hash_tecnico,
        )
        if historico:
            raise IdentityValidationError(
                "Dispositivo revogado exige reprovisionamento administrativo."
            )
        if int(versao_sessao or 0) != 1:
            raise IdentityValidationError(
                "Primeiro acesso exige versão de sessão 1."
            )
        dispositivo = self.provisionar_dispositivo(
            instalacao_id=str(instalacao["id"]),
            identificacao_tecnica=identificacao_tecnica,
            actor=f"instalacao:{instalacao['id']}",
        )
        return ProtectedIdentity(
            oficina_id=str(oficina["id"]),
            instalacao_id=str(instalacao["id"]),
            dispositivo_id=str(dispositivo["id"]),
            versao_sessao=int(dispositivo["versao_sessao"]),
        )

    def revogar_dispositivo(
        self, *, dispositivo_id: str, actor: str, motivo: str = ""
    ) -> dict[str, Any]:
        device_id = self._uuid(dispositivo_id, "dispositivo_id")
        actor_normalizado = self._texto_obrigatorio(
            actor, "Ator da auditoria"
        )
        response = self._client.rpc(
            "frs_revogar_dispositivo",
            {
                "p_dispositivo_id": device_id,
                "p_actor": actor_normalizado,
                "p_motivo": str(motivo or "").strip()[:500],
            },
        ).execute()
        rows = list(getattr(response, "data", None) or [])
        if not rows:
            raise IdentityValidationError("Dispositivo não encontrado.")
        row = dict(rows[0])
        return row

    def revogar_instalacao(
        self, *, instalacao_id: str, actor: str, motivo: str = ""
    ) -> dict[str, Any]:
        installation_id = self._uuid(instalacao_id, "instalacao_id")
        actor_normalizado = self._texto_obrigatorio(
            actor, "Ator da auditoria"
        )
        response = self._client.rpc(
            "frs_revogar_instalacao",
            {
                "p_instalacao_id": installation_id,
                "p_actor": actor_normalizado,
                "p_motivo": str(motivo or "").strip()[:500],
            },
        ).execute()
        rows = list(getattr(response, "data", None) or [])
        if not rows:
            raise IdentityValidationError("Instalação não encontrada.")
        return dict(rows[0])

    def vincular_usuario_oficina(
        self,
        *,
        oficina_id: str,
        usuario_id: str,
        perfil: str,
        actor: str,
    ) -> dict[str, Any]:
        oficina = self._uuid(oficina_id, "oficina_id")
        usuario = self._uuid(usuario_id, "usuario_id")
        perfil_normalizado = str(perfil or "").strip().upper()
        if perfil_normalizado not in {
            "ADMIN_OFICINA",
            "OPERADOR",
            "FINANCEIRO",
            "LOGISTICA",
        }:
            raise IdentityValidationError("Perfil de usuário inválido.")
        self._obter_oficina(oficina)
        row = {
            "oficina_id": oficina,
            "usuario_id": usuario,
            "perfil": perfil_normalizado,
            "status": "ATIVO",
        }
        existing = self._primeiro(
            "oficina_usuarios",
            oficina_id=oficina,
            usuario_id=usuario,
        )
        if existing:
            changed = (
                str(existing.get("status") or "") != "ATIVO"
                or str(existing.get("perfil") or "") != perfil_normalizado
            )
            if changed:
                response = (
                    self._client.table("oficina_usuarios")
                    .update(
                        {
                            "perfil": perfil_normalizado,
                            "status": "ATIVO",
                            "revogado_em": None,
                        }
                    )
                    .eq("id", existing.get("id"))
                    .execute()
                )
                rows = list(getattr(response, "data", None) or [])
                if not rows:
                    raise IdentityProvisioningError(
                        "Não foi possível reativar o vínculo do usuário."
                    )
                existing = dict(rows[0])
            self._auditar(
                "usuario_vinculado_oficina",
                actor,
                oficina_id=oficina,
            )
            return existing
        response = self._client.table("oficina_usuarios").insert(row).execute()
        rows = list(getattr(response, "data", None) or [])
        if not rows:
            raise IdentityProvisioningError(
                "Não foi possível vincular o usuário à oficina."
            )
        created = dict(rows[0])
        self._auditar(
            "usuario_vinculado_oficina",
            actor,
            oficina_id=oficina,
        )
        return created

    def revogar_usuario_oficina(
        self,
        *,
        oficina_id: str,
        usuario_id: str,
        actor: str,
        motivo: str = "",
    ) -> dict[str, Any]:
        oficina = self._uuid(oficina_id, "oficina_id")
        usuario = self._uuid(usuario_id, "usuario_id")
        existing = self._primeiro(
            "oficina_usuarios",
            oficina_id=oficina,
            usuario_id=usuario,
            status="ATIVO",
        )
        if not existing:
            raise IdentityValidationError("Vínculo ativo não encontrado.")
        response = (
            self._client.table("oficina_usuarios")
            .update(
                {
                    "status": "REVOGADO",
                    "revogado_em": datetime.now(timezone.utc).isoformat(),
                }
            )
            .eq("id", existing.get("id"))
            .execute()
        )
        rows = list(getattr(response, "data", None) or [])
        if not rows:
            raise IdentityProvisioningError(
                "Não foi possível revogar o vínculo do usuário."
            )
        self._auditar(
            "usuario_revogado_oficina",
            actor,
            oficina_id=oficina,
        )
        return dict(rows[0])

    def provisionar_oficina_beta(
        self,
        *,
        actor: str = "provisionamento-beta-1068",
        identificador_beta: str | None = None,
    ) -> dict[str, Any]:
        actor_normalizado = self._texto_obrigatorio(
            actor, "Ator da auditoria"
        )
        token_beta = str(identificador_beta or "").strip() or uuid4().hex
        nome = f"FRS OFICINA BETA 1.0.68 (TESTE) {token_beta[:8]}"
        email = f"beta-{token_beta[:12]}@frs-beta.test"
        existente = self._primeiro("oficinas", email=email)
        if existente:
            if existente.get("excluido_em"):
                raise IdentityValidationError("Oficina beta excluída.")
            self._exigir_estado(existente, "ATIVA", "Oficina")
            self._auditar(
                "oficina_beta_provisionamento_idempotente",
                actor_normalizado,
                oficina_id=existente.get("id"),
            )
            return existente
        existente = self._primeiro("oficinas", nome=nome)
        if existente:
            if existente.get("excluido_em"):
                raise IdentityValidationError("Oficina beta excluída.")
            self._exigir_estado(existente, "ATIVA", "Oficina")
            self._auditar(
                "oficina_beta_provisionamento_idempotente",
                actor_normalizado,
                oficina_id=existente.get("id"),
            )
            return existente

        dados = {
            "id": str(uuid4()),
            "nome": nome,
            "documento": None,
            "email": email,
            "status": "ATIVA",
            "fuso_horario": "America/Sao_Paulo",
        }
        oficina = self._inserir_ou_resolver(
            "oficinas",
            dados,
            filtros={"email": email},
            campos_esperados={
                "nome": nome,
                "email": email,
                "status": "ATIVA",
            },
            mensagem_conflito="Não foi possível criar a oficina beta sem duplicidade.",
        )
        self._auditar(
            "oficina_beta_provisionada",
            actor_normalizado,
            oficina_id=oficina.get("id"),
        )
        return oficina

    def provisionar_instalacao_beta(
        self,
        *,
        oficina_id: str,
        credencial_instalacao: str,
        actor: str = "provisionamento-beta-1068",
    ) -> dict[str, Any]:
        publico = f"beta-inst-{uuid4().hex[:12]}"
        return self.provisionar_instalacao(
            oficina_id=oficina_id,
            credencial_instalacao=credencial_instalacao,
            identificador_publico=publico,
            apelido="FRS Oficina 1.0.68 Beta (sandbox)",
            actor=actor,
        )

    def _obter_oficina(self, oficina_id: str) -> dict[str, Any]:
        oficina = self._primeiro("oficinas", id=oficina_id)
        if not oficina:
            raise IdentityValidationError("Oficina não encontrada.")
        if oficina.get("excluido_em"):
            raise IdentityValidationError("Oficina excluída logicamente.")
        return oficina

    def _obter_instalacao(self, instalacao_id: str) -> dict[str, Any]:
        instalacao = self._primeiro("instalacoes", id=instalacao_id)
        if not instalacao:
            raise IdentityValidationError("Instalação não encontrada.")
        return instalacao

    @staticmethod
    def _exigir_estado(
        entidade: dict[str, Any], estado_esperado: str, nome: str
    ) -> None:
        if str(entidade.get("status") or "").upper() != estado_esperado:
            raise IdentityValidationError(
                f"{nome} não está em estado {estado_esperado}."
            )

    def _hash_hmac(self, valor: str, *, finalidade: str) -> str:
        valor_normalizado = self._texto_obrigatorio(
            valor, f"Valor para hash de {finalidade}"
        )
        mensagem = f"{finalidade}:{valor_normalizado}".encode("utf-8")
        digest = hmac.new(
            self._hmac_secret, mensagem, hashlib.sha256
        ).hexdigest()
        resultado = f"hmac-sha256:{digest}"
        if not _HMAC_RE.fullmatch(resultado):
            raise IdentityProvisioningError("Hash HMAC interno inválido.")
        return resultado

    def _primeiro(self, tabela: str, **filtros: Any) -> dict[str, Any] | None:
        consulta = self._client.table(tabela).select("*")
        for campo, valor in filtros.items():
            consulta = consulta.eq(campo, valor)
        resposta = consulta.limit(1).execute()
        linhas = list(getattr(resposta, "data", None) or [])
        return dict(linhas[0]) if linhas else None

    def _inserir_ou_resolver(
        self,
        tabela: str,
        dados: dict[str, Any],
        *,
        filtros: dict[str, Any],
        campos_esperados: dict[str, Any],
        mensagem_conflito: str,
    ) -> dict[str, Any]:
        try:
            resposta = self._client.table(tabela).insert(dados).execute()
        except Exception as exc:
            existente = self._primeiro(tabela, **filtros) if filtros else None
            if existente:
                if not all(
                    existente.get(campo) == valor
                    for campo, valor in campos_esperados.items()
                ):
                    raise IdentityConflictError(mensagem_conflito) from exc
                return existente
            if self._erro_unicidade(exc):
                raise IdentityConflictError(mensagem_conflito) from exc
            raise IdentityProvisioningError(
                f"Falha ao persistir {tabela} no Supabase."
            ) from exc
        linhas = list(getattr(resposta, "data", None) or [])
        if not linhas:
            raise IdentityProvisioningError(
                f"Supabase não retornou o registro criado em {tabela}."
            )
        return dict(linhas[0])

    @staticmethod
    def _erro_unicidade(exc: Exception) -> bool:
        texto = str(exc or "").lower()
        return any(
            marcador in texto
            for marcador in ("23505", "duplicate", "unique constraint")
        )

    @staticmethod
    def _normalizar_documento(valor: Any) -> str | None:
        texto = str(valor or "").strip()
        normalizado = re.sub(r"[^0-9]", "", texto)
        if not normalizado:
            return None
        if len(normalizado) not in {11, 14}:
            raise IdentityValidationError(
                "Documento deve possuir 11 ou 14 dígitos."
            )
        if not re.fullmatch(r"[0-9./-]+", texto):
            raise IdentityValidationError("Documento contém caracteres inválidos.")
        return normalizado

    @staticmethod
    def _normalizar_email(valor: Any) -> str | None:
        texto = str(valor or "").strip().lower()
        if not texto:
            return None
        if len(texto) > 254 or not _EMAIL_RE.fullmatch(texto):
            raise IdentityValidationError("E-mail inválido.")
        return texto

    @staticmethod
    def _normalizar_identificador_publico(valor: Any) -> str:
        texto = str(valor or "").strip().lower()
        if (
            not 8 <= len(texto) <= 128
            or not _PUBLIC_ID_RE.fullmatch(texto)
        ):
            raise IdentityValidationError(
                "Identificador público de instalação inválido."
            )
        return texto

    @staticmethod
    def _texto_obrigatorio(valor: Any, campo: str) -> str:
        texto = str(valor or "").strip()
        if not texto:
            raise IdentityValidationError(f"{campo} é obrigatório.")
        return texto

    @classmethod
    def _texto_opcional_limitado(
        cls, valor: Any, *, limite: int, campo: str
    ) -> str | None:
        texto = str(valor or "").strip()
        if not texto:
            return None
        if len(texto) > limite:
            raise IdentityValidationError(
                f"{campo} excede {limite} caracteres."
            )
        return texto

    @staticmethod
    def _uuid(obter: Any, campo: str) -> str:
        try:
            return str(UUID(str(obter or "")))
        except (TypeError, ValueError) as exc:
            raise IdentityValidationError(f"{campo} inválido.") from exc

    def _auditar(
        self,
        evento: str,
        actor: str,
        **identificadores: Any,
    ) -> None:
        self._audit_callback(
            {
                "evento": evento,
                "actor": self._texto_obrigatorio(actor, "Ator da auditoria"),
                **{
                    chave: str(valor)
                    for chave, valor in identificadores.items()
                    if valor not in (None, "")
                },
            }
        )

    @staticmethod
    def _log_audit(evento: dict[str, Any]) -> None:
        LOGGER.info("frs.identity.audit=%s", json.dumps(evento, sort_keys=True))


def get_identity_provisioning_service() -> IdentityProvisioningService:
    """Cria o serviço administrativo sem expor configuração ao cliente."""
    from infra.supabase_client import get_supabase_admin_client_cached

    client = get_supabase_admin_client_cached()

    def audit_duravel(evento: dict[str, Any]) -> None:
        response = (
            client.table("auditoria_central")
            .insert(
                {
                    "actor": str(evento.get("actor") or ""),
                    "acao": str(evento.get("evento") or ""),
                    "entidade": "identidade",
                    "oficina_id": evento.get("oficina_id"),
                    "instalacao_id": evento.get("instalacao_id"),
                    "dispositivo_id": evento.get("dispositivo_id"),
                    "detalhe": {},
                }
            )
            .execute()
        )
        if not list(getattr(response, "data", None) or []):
            raise IdentityProvisioningError(
                "Auditoria administrativa não foi persistida."
            )

    return IdentityProvisioningService(
        client,
        audit_callback=audit_duravel,
    )
