/* tslint:disable */
/* eslint-disable */

export class Filter {
    free(): void;
    [Symbol.dispose](): void;
    /**
     * `meta_json`: the model's meta.json. `weights`: its weights.bin.
     */
    constructor(meta_json: string, weights: Uint8Array);
    /**
     * The score for one reaction, from the product's and the reactants'
     * fingerprints — in that order, which is not symmetric.
     */
    score(product: Float32Array, reactants: Float32Array): number;
    /**
     * The score for a reaction SMILES, as `/fast_filter_evaluate` returns it.
     *
     * `fingerprint(smiles)` must return a Float32Array of the model's width,
     * or null for a molecule it could not parse — which becomes the zero
     * fingerprint, as upstream's does.
     */
    scoreReaction(reaction: string, fingerprint: Function): number;
    readonly fingerprintLen: number;
}

export type InitInput = RequestInfo | URL | Response | BufferSource | WebAssembly.Module;

export interface InitOutput {
    readonly memory: WebAssembly.Memory;
    readonly __wbg_filter_free: (a: number, b: number) => void;
    readonly filter_fingerprintLen: (a: number) => number;
    readonly filter_new: (a: number, b: number, c: number, d: number) => [number, number, number];
    readonly filter_score: (a: number, b: number, c: number, d: number, e: number) => [number, number, number];
    readonly filter_scoreReaction: (a: number, b: number, c: number, d: any) => [number, number, number];
    readonly __wbindgen_malloc: (a: number, b: number) => number;
    readonly __wbindgen_realloc: (a: number, b: number, c: number, d: number) => number;
    readonly __wbindgen_exn_store: (a: number) => void;
    readonly __externref_table_alloc: () => number;
    readonly __wbindgen_externrefs: WebAssembly.Table;
    readonly __externref_table_dealloc: (a: number) => void;
    readonly __wbindgen_start: () => void;
}

export type SyncInitInput = BufferSource | WebAssembly.Module;

/**
 * Instantiates the given `module`, which can either be bytes or
 * a precompiled `WebAssembly.Module`.
 *
 * @param {{ module: SyncInitInput }} module - Passing `SyncInitInput` directly is deprecated.
 *
 * @returns {InitOutput}
 */
export function initSync(module: { module: SyncInitInput } | SyncInitInput): InitOutput;

/**
 * If `module_or_path` is {RequestInfo} or {URL}, makes a request and
 * for everything else, calls `WebAssembly.instantiate` directly.
 *
 * @param {{ module_or_path: InitInput | Promise<InitInput> }} module_or_path - Passing `InitInput` directly is deprecated.
 *
 * @returns {Promise<InitOutput>}
 */
export default function __wbg_init (module_or_path?: { module_or_path: InitInput | Promise<InitInput> } | InitInput | Promise<InitInput>): Promise<InitOutput>;
