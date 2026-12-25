import { Injectable, signal } from '@angular/core';

/** The parts of the Wallet Standard this site uses. MetaMask and Jupiter both support it. */
interface Account {
  address: string;
}
export interface Wallet {
  name: string;
  icon: string;
  chains: readonly string[];
  accounts: readonly Account[];
  features: Record<string, unknown>;
}
interface Connect {
  connect(): Promise<{ accounts: readonly Account[] }>;
}
interface SignMessage {
  signMessage(input: { account: Account; message: Uint8Array }): Promise<readonly { signature: Uint8Array }[]>;
}
interface SignAndSend {
  signAndSendTransaction(input: {
    account: Account;
    transaction: Uint8Array;
    chain: string;
  }): Promise<readonly { signature: Uint8Array }[]>;
}

export type WalletFailure = 'rejected' | 'insufficient_funds' | 'wallet_error';

export class WalletError extends Error {
  constructor(readonly code: WalletFailure) {
    super(
      {
        rejected: 'You cancelled this in your wallet.',
        insufficient_funds: 'That wallet doesn’t have enough SOL.',
        wallet_error: 'Your wallet couldn’t finish this. Open it, check that it’s unlocked, and try again.',
      }[code],
    );
  }
}

/** Talks to the browser's wallets. Keys never leave the wallet. */
@Injectable({ providedIn: 'root' })
export class Wallets {
  readonly found = signal<Wallet[]>([]);

  constructor() {
    const register = (...wallets: Wallet[]) => {
      const usable = wallets.filter(
        (wallet) =>
          wallet.chains.some((chain) => chain.startsWith('solana:')) &&
          'standard:connect' in wallet.features &&
          'solana:signMessage' in wallet.features,
      );
      this.found.update((known) => [...known, ...usable.filter((w) => !known.some((k) => k.name === w.name))]);
      return () => {};
    };
    window.addEventListener('wallet-standard:register-wallet', (event) =>
      (event as CustomEvent<(api: { register: typeof register }) => void>).detail({ register }),
    );
    window.dispatchEvent(new CustomEvent('wallet-standard:app-ready', { detail: { register } }));
  }

  async connect(wallet: Wallet, address?: string): Promise<Account> {
    const { accounts } = await attempt(() => (wallet.features['standard:connect'] as Connect).connect());
    const account = address ? accounts.find((a) => a.address === address) : accounts[0];
    if (!account) {
      throw new Error(
        address
          ? `Switch ${wallet.name} to the account you signed in with, which ends in ${address.slice(-4)}.`
          : 'No Solana account was shared. Add one in your wallet, then try again.',
      );
    }
    return account;
  }

  async sign(wallet: Wallet, account: Account, message: string): Promise<string> {
    const feature = wallet.features['solana:signMessage'] as SignMessage;
    const [result] = await attempt(() => feature.signMessage({ account, message: new TextEncoder().encode(message) }));
    return btoa(String.fromCharCode(...result.signature));
  }

  /** The wallet shows the amount and recipient, then signs and sends. Returns the transaction's signature. */
  async send(wallet: Wallet, account: Account, transaction: string, network: string): Promise<string> {
    const feature = wallet.features['solana:signAndSendTransaction'] as SignAndSend | undefined;
    if (!feature) {
      throw new WalletError('wallet_error');
    }
    const bytes = Uint8Array.from(atob(transaction), (char) => char.charCodeAt(0));
    const [result] = await attempt(() =>
      feature.signAndSendTransaction({ account, transaction: bytes, chain: `solana:${network}` }),
    );
    return base58(result.signature);
  }
}

async function attempt<T>(action: () => Promise<T>): Promise<T> {
  try {
    return await action();
  } catch (error) {
    const { code, message } = error as { code?: number; message?: string };
    if (code === 4001 || /reject|cancel|denied|declin/i.test(message ?? '')) {
      throw new WalletError('rejected');
    }
    throw new WalletError(/insufficient|0x1\b/i.test(message ?? '') ? 'insufficient_funds' : 'wallet_error');
  }
}

const ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';

export function base58(bytes: Uint8Array): string {
  let number = bytes.reduce((total, byte) => total * 256n + BigInt(byte), 0n);
  let text = '';
  while (number > 0n) {
    text = ALPHABET[Number(number % 58n)] + text;
    number /= 58n;
  }
  const zeros = bytes.findIndex((byte) => byte !== 0);
  return '1'.repeat(zeros < 0 ? bytes.length : zeros) + text;
}
