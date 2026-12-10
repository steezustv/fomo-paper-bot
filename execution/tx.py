"""Build a signed versioned transaction from a Jupiter /swap/v2/build response."""

from __future__ import annotations

import base64
import math

from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction


def micro_lamports(priority_fee_lamports: int, cu_limit: int) -> int:
    """Compute-unit price so `price * cu_limit / 1_000_000` ~= the priority fee."""
    if cu_limit <= 0 or priority_fee_lamports <= 0:
        return 0
    return max(1, math.ceil(priority_fee_lamports * 1_000_000 / cu_limit))


def capped_priority_fee(requested: int, cap: int) -> int:
    if cap <= 0:
        return max(0, requested)
    return max(0, min(requested, cap))


def parse_blockhash(meta: dict) -> Hash:
    raw = (meta or {}).get("blockhash")
    if isinstance(raw, str):
        return Hash.from_string(raw)
    if isinstance(raw, (bytes, bytearray)):
        return Hash.from_bytes(bytes(raw))
    if isinstance(raw, list):
        return Hash.from_bytes(bytes(int(b) & 0xFF for b in raw))
    raise ValueError("Jupiter build response is missing a blockhash")


def _instruction(raw: dict) -> Instruction:
    accounts = [
        AccountMeta(
            Pubkey.from_string(item["pubkey"]),
            bool(item.get("isSigner")),
            bool(item.get("isWritable")),
        )
        for item in (raw.get("accounts") or [])
    ]
    data = raw.get("data") or ""
    payload = base64.b64decode(data) if isinstance(data, str) else bytes(data)
    return Instruction(Pubkey.from_string(raw["programId"]), payload, accounts)


def _lookup_tables(raw: dict | None) -> list[AddressLookupTableAccount]:
    tables = []
    for key, addresses in (raw or {}).items():
        tables.append(AddressLookupTableAccount(
            Pubkey.from_string(key),
            [Pubkey.from_string(addr) for addr in addresses],
        ))
    return tables


def build_signed_swap(
    build: dict,
    keypair: Keypair,
    *,
    cu_limit: int,
    priority_fee_lamports: int,
) -> tuple[bytes, int]:
    """Compile Jupiter instructions with our compute budget and sign them.

    Jupiter's own compute-budget instruction is dropped so PRIORITY_FEE_LAMPORTS
    is the fee that actually lands in the transaction.
    """
    if not build.get("swapInstruction"):
        raise ValueError("Jupiter build response has no swap instruction")
    blockhash = parse_blockhash(build.get("blockhashWithMetadata") or {})
    last_valid = int((build.get("blockhashWithMetadata") or {}).get("lastValidBlockHeight") or 0)
    price = micro_lamports(priority_fee_lamports, cu_limit)
    instructions: list[Instruction] = [
        set_compute_unit_limit(int(cu_limit)),
        set_compute_unit_price(int(price)),
    ]
    for raw in build.get("setupInstructions") or []:
        instructions.append(_instruction(raw))
    instructions.append(_instruction(build["swapInstruction"]))
    if build.get("cleanupInstruction"):
        instructions.append(_instruction(build["cleanupInstruction"]))
    for raw in build.get("otherInstructions") or []:
        instructions.append(_instruction(raw))
    if build.get("tipInstruction"):
        instructions.append(_instruction(build["tipInstruction"]))

    message = MessageV0.try_compile(
        keypair.pubkey(),
        instructions,
        _lookup_tables(build.get("addressesByLookupTableAddress")),
        blockhash,
    )
    signed = VersionedTransaction(message, [keypair])
    return bytes(signed), last_valid


def sign_serialized_transaction(raw_b64: str, keypair: Keypair) -> bytes:
    raw = base64.b64decode(raw_b64)
    tx = VersionedTransaction.from_bytes(raw)
    signed = VersionedTransaction(tx.message, [keypair])
    return bytes(signed)


def encode_transaction(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")
