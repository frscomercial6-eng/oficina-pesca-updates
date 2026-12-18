# -*- coding: utf-8 -*-
"""Validação de licença assíncrona para não travar a interface do Tk.

Um único worker processa as validações em fila. A UI apenas enfileira e
consulta o resultado por ``after``; o worker nunca toca em widgets. O cache
em memória evita repetir a custosa coleta de identidade de máquina (PowerShell
CIM/TPM) dentro de poucos minutos.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

_POSITIVE_TTL_SEGUNDOS = 5 * 60
_NEGATIVE_TTL_SEGUNDOS = 5
_REVALIDAR_A_POSITIVE_AOS_SEGUNDOS = 2 * 60
_SKIP_RELOGIO_SEGUNDOS = 300


@dataclass(frozen=True)
class LicenseSnapshot:
    """Estado estável da licença, no mesmo formato do status centralizado."""

    valid: bool
    tipo: str
    cliente: str
    validade: str
    mensagem: str
    checked_at: datetime
    license_id: str = ""
    expires_at: str = ""
    not_before: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ativa": bool(self.valid),
            "bloqueada": not bool(self.valid),
            "licenca_ativa": bool(self.valid),
            "trial_ativo": False,
            "mensagem": str(self.mensagem or "").strip(),
            "cliente": str(self.cliente or "").strip(),
            "validade": str(self.validade or "").strip(),
            "tipo": str(self.tipo or "INATIVA").strip().upper(),
            "dias_trial_restantes": 0,
            "data_limite_trial": "",
            "validacao_remota_ok": bool(self.valid),
            "validacao_remota_msg": "" if self.valid else str(self.mensagem or "").strip(),
        }


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _normalizar_validade(valor: str) -> str:
    texto = str(valor or "").strip()
    if not texto or texto.upper() == "PERMANENTE":
        return texto or "PERMANENTE"
    if len(texto) > 10 and ("T" in texto or "+" in texto or texto.endswith("Z")):
        return texto[:10]
    return texto


def _tipo_por_plano(plano: str, validade: str) -> str:
    plano = str(plano or "").strip().upper()
    if plano in {"PERMANENTE", "VITALICO", "VITALICIO"}:
        return "PERMANENTE"
    if plano in {"MENSAL", "TRIMESTRAL", "SEMESTRAL", "ANUAL"}:
        return plano
    if not validade or str(validade).upper() == "PERMANENTE":
        return "ATIVA"
    try:
        from datetime import date

        dias = max((date.fromisoformat(str(validade)[:10]) - date.today()).days, 0)
    except Exception:
        return "MENSAL"
    if dias >= 365:
        return "ANUAL"
    if dias >= 180:
        return "SEMESTRAL"
    if dias >= 90:
        return "TRIMESTRAL"
    return "MENSAL"


class LicenseValidationService:
    """Valida licenças em background e mantém cache curto em memória."""

    def __init__(self, storage=None):
        self._storage_override = storage
        self._storage = None
        self._lock = threading.RLock()
        self._requests: "queue.Queue[tuple[str, str, str, str]]" = queue.Queue()
        self._results: "queue.Queue[tuple[str, str, LicenseSnapshot]]" = queue.Queue()
        self._worker: threading.Thread | None = None
        self._worker_lock = threading.Lock()
        self._positive: dict[str, tuple[float, LicenseSnapshot]] = {}
        self._negative: dict[str, tuple[float, LicenseSnapshot]] = {}
        self._inflight: dict[str, str] = {}
        self._status: LicenseSnapshot | None = None
        self._status_key = ""

    # ------------------------------------------------------------------
    # Infraestrutura
    # ------------------------------------------------------------------
    def _get_storage(self):
        if self._storage_override is not None:
            return self._storage_override
        if self._storage is not None:
            return self._storage
        from licensing import LicenseStorage

        try:
            import config

            root = config._caminho_dados_licenca()
        except Exception:
            root = None
        self._storage = LicenseStorage(root) if root else LicenseStorage()
        return self._storage

    def _start_worker(self) -> None:
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(
                target=self._worker_loop,
                name="ofp-license-validation",
                daemon=True,
            )
            self._worker.start()

    def _worker_loop(self) -> None:
        while True:
            try:
                job_id, key, chave, _origem = self._requests.get()
            except Exception:
                return
            try:
                ok, msg, payload, checked_at = self._validar_chave(chave)
                snapshot = self._snapshot_resultado(
                    ok=ok,
                    msg=msg,
                    payload=payload,
                    checked_at=checked_at,
                )
            except Exception as exc:
                snapshot = LicenseSnapshot(
                    valid=False,
                    tipo="INATIVA",
                    cliente="",
                    validade="",
                    mensagem="Falha na validação da licença.",
                    checked_at=_agora(),
                )
                # Evita vazar detalhes internos para a interface; o log do
                # processo pode conter o detalhe completo.
                del exc
            self._results.put((job_id, key, snapshot))

    def _validar_chave(self, chave: str) -> tuple[bool, str, dict, datetime]:
        texto = str(chave or "").strip()
        if texto.upper().startswith("OFP-TKN-"):
            import config

            ok, msg, payload = config.validar_token_acesso(texto)
            if not ok:
                return False, str(msg or "Token inválido."), {}, _agora()
            payload = dict(payload or {})
            payload.setdefault("tipo", "TOKEN")
            payload.setdefault("val", payload.get("exp", ""))
            payload.setdefault("cliente", payload.get("uid", ""))
            return True, "Token de acesso válido.", payload, _agora()

        if texto.startswith("{") or "FRS-A-" in texto.upper():
            from licensing import LicenseStorage
            from licensing.license_verifier import LicenseVerifier

            storage = self._get_storage()
            validation = LicenseVerifier(storage).verify(texto)
            payload = dict(validation.payload or {})
            return True, "Licença Ed25519 válida.", payload, validation.checked_at

        import config

        ok, msg, payload = config.validar_chave_licenca(texto)
        if not ok:
            return False, str(msg or "Licença inválida."), {}, _agora()
        payload = dict(payload or {})
        payload.setdefault("tipo", "ATIVA")
        payload.setdefault("val", payload.get("validade", ""))
        return True, str(msg or "Licença válida."), payload, _agora()

    def _snapshot_resultado(
        self,
        ok: bool,
        msg: str,
        payload: dict,
        checked_at: datetime,
    ) -> LicenseSnapshot:
        if not ok:
            return LicenseSnapshot(
                valid=False,
                tipo="INATIVA",
                cliente="",
                validade="",
                mensagem=str(msg or "Licença inválida."),
                checked_at=checked_at,
            )

        validade = _normalizar_validade(
            str(payload.get("val") or payload.get("expires_at") or "")
        )
        tipo = str(payload.get("tipo") or "").strip().upper()
        if not tipo:
            tipo = _tipo_por_plano(
                str(payload.get("plano") or payload.get("tipo") or ""),
                validade,
            )
        cliente = str(
            payload.get("cliente")
            or payload.get("customer_id")
            or payload.get("uid")
            or ""
        ).strip()
        return LicenseSnapshot(
            valid=True,
            tipo=tipo or "ATIVA",
            cliente=cliente,
            validade=validade,
            mensagem=str(msg or "Licença válida."),
            checked_at=checked_at,
            license_id=str(payload.get("license_id") or ""),
            expires_at=str(payload.get("expires_at") or ""),
            not_before=str(payload.get("not_before") or ""),
        )

    def _obter_chave(self) -> tuple[str, str]:
        try:
            texto = self._get_storage().load_license() or ""
            if texto:
                return str(texto), "licenca_local"
        except Exception:
            pass

        try:
            import config

            for caminho in getattr(config, "_caminhos_licenca_externa", lambda: [])():
                try:
                    if not os.path.exists(caminho):
                        continue
                    if str(caminho).lower().endswith(".key"):
                        with open(caminho, "r", encoding="utf-8") as handle:
                            chave = "".join(handle.read().split()).strip()
                    else:
                        with open(caminho, "r", encoding="utf-8") as handle:
                            dados = json.load(handle)
                        if not isinstance(dados, dict):
                            continue
                        chave = str(
                            dados.get("chave")
                            or dados.get("licenca")
                            or dados.get("license_key")
                            or ""
                        ).strip()
                    if chave:
                        return chave, "licenca_arquivo"
                except Exception:
                    continue
        except Exception:
            pass

        try:
            import config

            for base in (getattr(config, "DIRETORIO_ATUAL", ""), getattr(config, "DIRETORIO_DADOS", "")):
                if not base:
                    continue
                caminho = os.path.join(base, str(getattr(config, "TOKEN_ARQUIVO_NOME", "acesso.token")))
                try:
                    if os.path.exists(caminho):
                        with open(caminho, "r", encoding="utf-8") as handle:
                            texto = handle.read().strip()
                        if texto:
                            return texto, "token"
                except Exception:
                    continue
        except Exception:
            pass

        return "", ""

    def _cache_key(self, chave: str) -> str:
        try:
            installation = self._get_storage().get_or_create_installation_id()
        except Exception:
            installation = ""
        try:
            from licensing.machine_identity import legacy_node_material

            epoch = legacy_node_material()
        except Exception:
            epoch = ""
        material = f"{str(chave or '')}\0{installation}\0{epoch}"
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def submit_status(self) -> bool:
        """Enfileira a validação da licença atual (nunca bloqueia)."""
        self._start_worker()
        chave, _origem = self._obter_chave()
        if not chave:
            with self._lock:
                self._status = None
                self._status_key = ""
            return False

        key = self._cache_key(chave)
        agora = time.monotonic()
        with self._lock:
            positivo = self._positive.get(key)
            if positivo and positivo[0] > agora:
                self._status = positivo[1]
                self._status_key = key
                return True
            negativo = self._negative.get(key)
            if negativo and negativo[0] > agora:
                self._status = negativo[1]
                self._status_key = key
                return True
            if key in self._inflight:
                return True
            job_id = uuid.uuid4().hex
            self._inflight[key] = job_id

        self._requests.put((job_id, key, chave, ""))
        return True

    def poll(self) -> bool:
        """Drena resultados do worker. Chamar no thread da UI."""
        encontrou = False
        while True:
            try:
                _job_id, key, snapshot = self._results.get_nowait()
            except queue.Empty:
                break
            with self._lock:
                self._inflight.pop(key, None)
                if snapshot.valid:
                    self._positive[key] = (
                        time.monotonic() + _POSITIVE_TTL_SEGUNDOS,
                        snapshot,
                    )
                    self._negative.pop(key, None)
                else:
                    self._negative[key] = (
                        time.monotonic() + _NEGATIVE_TTL_SEGUNDOS,
                        snapshot,
                    )
                if self._status_key == key:
                    self._status = snapshot
                encontrou = True
        return encontrou

    def get_status(self) -> LicenseSnapshot | None:
        """Retorna o snapshot da licença atual, se já houver cache válido."""
        self.poll()
        chave, _origem = self._obter_chave()
        if not chave:
            with self._lock:
                self._status = None
                self._status_key = ""
            return None

        key = self._cache_key(chave)
        agora = time.monotonic()
        with self._lock:
            positivo = self._positive.get(key)
            if positivo and positivo[0] > agora:
                if self._snapshot_reutilizavel(positivo[1], chave, key):
                    self._status = positivo[1]
                    self._status_key = key
                    return positivo[1]
                self._positive.pop(key, None)
            negativo = self._negative.get(key)
            if negativo and negativo[0] > agora:
                if self._snapshot_reutilizavel(negativo[1], chave, key):
                    self._status = negativo[1]
                    self._status_key = key
                    return negativo[1]
                self._negative.pop(key, None)
            if self._status_key == key and self._status is not None:
                return self._status
            return None

    def _snapshot_reutilizavel(
        self,
        snapshot: LicenseSnapshot,
        chave: str,
        key: str,
    ) -> bool:
        if self._cache_key(chave) != key:
            return False
        if not snapshot.valid:
            return True
        agora = _agora()
        if snapshot.expires_at:
            try:
                from datetime import date

                texto = str(snapshot.expires_at)
                if len(texto) > 10 and ("T" in texto or "+" in texto or texto.endswith("Z")):
                    expira = datetime.fromisoformat(texto)
                    if expira.tzinfo is None:
                        expira = expira.replace(tzinfo=timezone.utc)
                else:
                    expira = datetime.combine(date.fromisoformat(texto[:10]), datetime.min.time(), tzinfo=timezone.utc)
                if agora > expira:
                    return False
            except Exception:
                return False
        if snapshot.not_before:
            try:
                texto = str(snapshot.not_before)
                if len(texto) > 10 and ("T" in texto or "+" in texto or texto.endswith("Z")):
                    inicio = datetime.fromisoformat(texto)
                    if inicio.tzinfo is None:
                        inicio = inicio.replace(tzinfo=timezone.utc)
                else:
                    inicio = datetime.combine(date.fromisoformat(texto[:10]), datetime.min.time(), tzinfo=timezone.utc)
                if agora < inicio:
                    return False
            except Exception:
                return False
        if snapshot.checked_at and agora.timestamp() < snapshot.checked_at.timestamp() - _SKIP_RELOGIO_SEGUNDOS:
            return False
        if snapshot.license_id:
            try:
                from licensing.revocation import RevocationStore

                if RevocationStore(self._get_storage()).is_revoked(snapshot.license_id):
                    return False
            except Exception:
                return False
        return True

    def remember_sync(self, resultado: dict | None, chave: str = "") -> None:
        """Guarda o resultado de uma validação síncrona como cache curto."""
        if not isinstance(resultado, dict):
            return
        chave = str(chave or "")
        with self._lock:
            key = self._cache_key(chave) if chave else ""
            if not key:
                return
            valido = resultado.get("licenca_ativa") is True
            snapshot = LicenseSnapshot(
                valid=valido,
                tipo=str(resultado.get("tipo") or ("ATIVA" if valido else "INATIVA")),
                cliente=str(resultado.get("cliente") or ""),
                validade=str(resultado.get("validade") or ""),
                mensagem=str(resultado.get("mensagem") or ("Licença válida." if valido else "Licença inativa.")),
                checked_at=_agora(),
            )
            if valido:
                self._positive[key] = (
                    time.monotonic() + _REVALIDAR_A_POSITIVE_AOS_SEGUNDOS,
                    snapshot,
                )
                self._negative.pop(key, None)
            else:
                self._negative[key] = (
                    time.monotonic() + _NEGATIVE_TTL_SEGUNDOS,
                    snapshot,
                )
            self._status = snapshot
            self._status_key = key

    def current_key(self) -> str:
        chave, _origem = self._obter_chave()
        return chave

    def has_validation(self, chave: str = "") -> bool:
        """True se há cache, resultado em voo ou validação concluída para a chave."""
        if not chave:
            return False
        key = self._cache_key(chave)
        agora = time.monotonic()
        with self._lock:
            if key in self._inflight:
                return True
            positivo = self._positive.get(key)
            if positivo and positivo[0] > agora:
                return True
            negativo = self._negative.get(key)
            if negativo and negativo[0] > agora:
                return True
            return False


_INSTANCE: LicenseValidationService | None = None
_INSTANCE_LOCK = threading.Lock()


def get_license_status_service() -> LicenseValidationService:
    global _INSTANCE
    with _INSTANCE_LOCK:
        if _INSTANCE is None:
            _INSTANCE = LicenseValidationService()
        return _INSTANCE