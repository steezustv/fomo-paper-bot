import base64

from solders.keypair import Keypair
from solders.transaction import VersionedTransaction

from execution.tx import build_signed_swap, capped_priority_fee, micro_lamports


def test_priority_fee_math_is_capped():
    assert micro_lamports(100_000, 200_000) == 500_000
    assert capped_priority_fee(5_000_000, 1_000_000) == 1_000_000
    assert capped_priority_fee(50_000, 1_000_000) == 50_000


def test_build_response_becomes_a_signed_versioned_transaction():
    keypair = Keypair()
    payload = {
        "swapInstruction": {
            "programId": "11111111111111111111111111111111",
            "accounts": [],
            "data": base64.b64encode(bytes([0])).decode(),
        },
        "setupInstructions": [],
        "otherInstructions": [],
        "addressesByLookupTableAddress": {},
        "blockhashWithMetadata": {
            "blockhash": [7] * 32,
            "lastValidBlockHeight": 99,
        },
    }
    raw, height = build_signed_swap(
        payload, keypair, cu_limit=200_000, priority_fee_lamports=100_000,
    )
    assert height == 99
    tx = VersionedTransaction.from_bytes(raw)
    assert len(tx.signatures) == 1
    assert bytes(tx.signatures[0]) != bytes(32)
