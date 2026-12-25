"""Wallet sign-in checks, NFT lookups and SOL transfers between two people.

The server never holds a private key. It prepares a transfer, the payer's own wallet
signs and sends it, and the server then reads the blockchain to confirm it.
"""

from __future__ import annotations

import base64
import io
import logging
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import HTTPException
from PIL import Image
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction

from .common import note
from .images import BadImage, clean
from .security import site_setting

log = logging.getLogger("moodmap")

PUBLIC_RPC = {"devnet": "https://api.devnet.solana.com", "mainnet": "https://api.mainnet-beta.solana.com"}
MEMO_PROGRAM = Pubkey.from_string("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")
FEE_ALLOWANCE = 100_000  # lamports kept back for the network fee, which is normally 5,000
LAMPORTS_PER_SOL = 1_000_000_000
# Images are only fetched from Helius's image proxy, never from an address inside an NFT.
NFT_IMAGE_HOST = "cdn.helius-rpc.com"

# What the person sees, and what the log keeps, for each way a payment can go wrong.
ERRORS = {
    "rejected": "The payment was cancelled in the wallet. Nothing was sent.",
    "insufficient_funds": "That wallet doesn't have enough SOL for the payment and the network fee.",
    "wallet_error": "The wallet couldn't send the payment. Open it, check the network, and try again.",
    "expired": "The network didn't pick up the payment in time. Nothing was sent, so you can try again.",
    "failed_on_chain": "The network refused the payment. Only the small network fee was used.",
    "mismatch": "The transaction found doesn't match this task, so it wasn't counted.",
    "network": "Solana isn't answering right now. If you already paid, this will catch up by itself.",
}


class SolanaDown(RuntimeError):
    pass


class Rpc:
    """A minimal JSON-RPC client."""

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._client = httpx.Client(timeout=20, transport=transport)

    def call(self, url: str, method: str, params):
        try:
            response = self._client.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise SolanaDown(method) from error
        if "error" in body:
            log.warning("Solana %s returned an error: %s", method, str(body["error"])[:200])
            raise SolanaDown(method)
        return body["result"]

    def get(self, url: str) -> httpx.Response:
        return self._client.get(url)

    def close(self) -> None:
        self._client.close()


def rpc(app, method: str, params, network: str | None = None):
    active = site_setting(app, "solana_network")
    network = network or active
    # A private RPC address belongs to one network. Older payments on the other use the public server.
    url = (site_setting(app, "solana_rpc_url") if network == active else "") or PUBLIC_RPC[network]
    return app.state.rpc.call(url, method, params)


# --- wallets --------------------------------------------------------------------


def read_address(value: str) -> str:
    try:
        key = Pubkey.from_string(value.strip())
    except ValueError as error:
        raise HTTPException(422, "That isn't a Solana wallet address.") from error
    if not key.is_on_curve():
        raise HTTPException(422, "That address can't sign in, because it isn't a personal wallet.")
    return str(key)


def signed_by(wallet: str, message: str, signature_base64: str) -> bool:
    try:
        signature = Signature.from_bytes(base64.b64decode(signature_base64, validate=True))
    except ValueError:
        return False
    return signature.verify(Pubkey.from_string(wallet), message.encode())


def owned_nfts(app, wallet: str, required: bool = False) -> list[dict]:
    """NFTs in a wallet, limited to the admin's collection when one is set."""
    url = site_setting(app, "nft_api_url")
    if not url:
        if required:
            raise HTTPException(503, "NFT lookups aren't switched on yet. Use a MetaMask or Jupiter wallet for now.")
        return []
    query = {"ownerAddress": wallet, "tokenType": "nonFungible", "page": 1, "limit": 50}
    if collection := site_setting(app, "nft_collection"):
        query["grouping"] = ["collection", collection]
    try:
        items = app.state.rpc.call(url, "searchAssets", query).get("items", [])
    except SolanaDown as error:
        raise HTTPException(503, "NFTs can't be looked up right now. Please try again soon.") from error
    found = []
    for item in items:
        if item.get("burnt"):
            continue
        content = item.get("content") or {}
        images = [f.get("cdn_uri") or "" for f in content.get("files") or [] if "video" not in (f.get("mime") or "")]
        image = next((u for u in images if _allowed_image(u)), "")
        found.append({"id": item["id"], "name": (content.get("metadata") or {}).get("name") or "NFT", "image": image})
    return found


def _allowed_image(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == NFT_IMAGE_HOST


def nft_image(app, url: str) -> Image.Image:
    if not _allowed_image(url):
        raise HTTPException(422, "That NFT doesn't have a picture we can load. Upload one instead.")
    try:
        response = app.state.rpc.get(url)  # redirects are off, so this can't be sent elsewhere
        response.raise_for_status()
        if len(response.content) > 15 * 1024 * 1024:
            raise BadImage("too large")
        return clean(response.content)
    except (httpx.HTTPError, BadImage, io.UnsupportedOperation) as error:
        raise HTTPException(502, "That NFT's picture couldn't be loaded. Upload one instead.") from error


# --- payments --------------------------------------------------------------------


def prepare(app, chore: dict, payer: str, payee: str, lamports: int) -> dict:
    """Write down a payment, then return the unsigned transfer for the wallet."""
    if payer == payee:
        raise HTTPException(422, "You can't pay your own wallet.")
    network = site_setting(app, "solana_network")
    settle_earlier(app, chore["id"])
    try:
        balance = rpc(app, "getBalance", [payer, {"commitment": "confirmed"}])["value"]
        latest = rpc(app, "getLatestBlockhash", [{"commitment": "confirmed"}])["value"]
    except SolanaDown as error:
        raise HTTPException(503, ERRORS["network"]) from error
    if balance < lamports + FEE_ALLOWANCE:
        raise HTTPException(402, ERRORS["insufficient_funds"])

    # A one-off address in the transfer lets the server find it even if the browser closes.
    reference = Keypair().pubkey()
    sender = Pubkey.from_string(payer)
    move = transfer(TransferParams(from_pubkey=sender, to_pubkey=Pubkey.from_string(payee), lamports=lamports))
    move = Instruction(move.program_id, move.data, [*move.accounts, AccountMeta(reference, False, False)])
    memo = Instruction(MEMO_PROGRAM, f"Travel Mood Map task {chore['id']}".encode(), [])
    message = Message.new_with_blockhash([move, memo], sender, Hash.from_string(latest["blockhash"]))
    transaction = bytes(Transaction.new_unsigned(message))

    with app.state.pool.connection() as conn:
        payment = conn.execute(
            """INSERT INTO sol_payments (chore_id, network, payer_wallet, payee_wallet, lamports, reference,
                   last_block_height) VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT DO NOTHING RETURNING *""",
            (chore["id"], network, payer, payee, lamports, str(reference), latest["lastValidBlockHeight"]),
        ).fetchone()
        if not payment:
            raise HTTPException(409, "A payment for this task is already on its way. Give it a minute, then refresh.")
        note(conn, "sol", payment["id"], "created", f"{lamports} lamports on {network}")
    return public(payment) | {"transaction": base64.b64encode(transaction).decode()}


def settle_earlier(app, chore_id: UUID) -> None:
    """Never prepare a second payment while an earlier one might still arrive."""
    with app.state.pool.connection() as conn:
        earlier = conn.execute(
            """SELECT * FROM sol_payments WHERE chore_id = %s
               AND (status IN ('pending', 'submitted', 'confirmed') OR error_code IN ('rejected', 'wallet_error'))""",
            (chore_id,),
        ).fetchall()
    for payment in earlier:
        # A wallet can report an error after sending, so the chain has the last word.
        if check(app, payment, trust_browser=payment["error_code"] == "rejected")["status"] == "confirmed":
            raise HTTPException(409, "This task is already paid.")


def submitted(app, payment: dict, signature: str) -> dict:
    try:
        signature = str(Signature.from_string(signature))
    except ValueError as error:
        raise HTTPException(422, "That isn't a Solana transaction signature.") from error
    with app.state.pool.connection() as conn:
        if conn.execute("SELECT 1 FROM sol_payments WHERE signature = %s AND id <> %s", (signature, payment["id"])).fetchone():
            raise HTTPException(409, "That transaction already paid for another task.")
        updated = conn.execute(
            """UPDATE sol_payments SET status = 'submitted', signature = %s, error_code = NULL, error_message = NULL
               WHERE id = %s AND status IN ('pending', 'submitted') RETURNING *""",
            (signature, payment["id"]),
        ).fetchone()
        if updated:
            note(conn, "sol", payment["id"], "submitted", signature)
    return check(app, updated or payment)


def failed(app, payment: dict, code: str, message: str | None = None) -> dict:
    status = "expired" if code == "expired" else "failed"
    with app.state.pool.connection() as conn:
        updated = conn.execute(
            """UPDATE sol_payments SET status = %s, error_code = %s, error_message = %s
               WHERE id = %s AND status IN ('pending', 'submitted') RETURNING *""",
            (status, code, message or ERRORS[code], payment["id"]),
        ).fetchone()
        if updated:
            note(conn, "sol", payment["id"], status, code)
    return updated or payment


def check(app, payment: dict, trust_browser: bool = False) -> dict:
    """Read the blockchain and settle a payment. Safe to call as often as you like."""
    if payment["status"] in ("confirmed", "expired") or payment["error_code"] in ("failed_on_chain", "mismatch"):
        return payment
    network = payment["network"]
    try:
        # Read the height first: anything not visible after this point really is too late.
        height = rpc(app, "getBlockHeight", [{"commitment": "finalized"}], network)
        found = rpc(app, "getSignaturesForAddress", [payment["reference"], {"limit": 10, "commitment": "confirmed"}], network)
        signatures = [entry["signature"] for entry in found]
        if payment["signature"] and payment["signature"] not in signatures:
            signatures.append(payment["signature"])
        for signature in signatures:
            result = rpc(
                app, "getTransaction",
                [signature, {"encoding": "jsonParsed", "commitment": "finalized", "maxSupportedTransactionVersion": 1}],
                network,
            )
            if result is None:
                if signature in [entry["signature"] for entry in found]:
                    return payment  # landed, and waiting to become final
                continue
            problem = _problem(result, payment)
            if not problem:
                return _confirm(app, payment, signature, result)
            if signature == payment["signature"]:
                return failed(app, payment, problem)
    except SolanaDown:
        return payment
    if trust_browser or height <= payment["last_block_height"]:
        return payment
    if payment["status"] in ("pending", "submitted"):
        return failed(app, payment, "expired")
    return payment


def _problem(result: dict, payment: dict) -> str:
    """Empty when this transaction really is the agreed transfer."""
    if (result.get("meta") or {}).get("err") is not None:
        return "failed_on_chain"
    message = result["transaction"]["message"]
    keys = {key["pubkey"]: key for key in message["accountKeys"]}
    payer = keys.get(payment["payer_wallet"])
    if payment["reference"] not in keys or not payer or not payer["signer"]:
        return "mismatch"
    for instruction in message["instructions"]:
        parsed = instruction.get("parsed")
        if instruction.get("program") == "system" and isinstance(parsed, dict) and parsed.get("type") == "transfer":
            info = parsed["info"]
            if (info["source"], info["destination"], int(info["lamports"])) == (
                payment["payer_wallet"], payment["payee_wallet"], payment["lamports"]
            ):
                return ""
    return "mismatch"


def _confirm(app, payment: dict, signature: str, result: dict) -> dict:
    with app.state.pool.connection() as conn:
        updated = conn.execute(
            """UPDATE sol_payments SET status = 'confirmed', signature = %s, slot = %s, fee_lamports = %s,
                   confirmed_at = now(), error_code = NULL, error_message = NULL
               WHERE id = %s AND status <> 'confirmed' RETURNING *""",
            (signature, result["slot"], result["meta"]["fee"], payment["id"]),
        ).fetchone()
        if updated:
            note(conn, "sol", payment["id"], "confirmed", f"slot {result['slot']}")
            conn.execute("UPDATE chores SET status = 'paid' WHERE id = %s", (payment["chore_id"],))
        else:
            updated = conn.execute("SELECT * FROM sol_payments WHERE id = %s", (payment["id"],)).fetchone()
    return updated


def public(payment: dict) -> dict:
    cluster = "" if payment["network"] == "mainnet" else "?cluster=devnet"
    return {
        "id": str(payment["id"]),
        "status": payment["status"],
        "network": payment["network"],
        "lamports": payment["lamports"],
        "payer": payment["payer_wallet"],
        "payee": payment["payee_wallet"],
        "signature": payment["signature"],
        "explorer": f"https://explorer.solana.com/tx/{payment['signature']}{cluster}" if payment["signature"] else None,
        "error": payment["error_message"],
        "created_at": payment["created_at"],
        "confirmed_at": payment["confirmed_at"],
    }


def settle_open(app) -> str:
    """Scheduled: finish payments whose browser was closed too early."""
    with app.state.pool.connection() as conn:
        rows = conn.execute(
            """SELECT * FROM sol_payments WHERE status IN ('pending', 'submitted')
               OR (error_code = 'wallet_error' AND created_at > now() - interval '10 minutes') LIMIT 50"""
        ).fetchall()
    for row in rows:
        check(app, row)
    return f"{len(rows)} checked"
