/* tslint:disable */
/* eslint-disable */

export class Recommender {
    free(): void;
    [Symbol.dispose](): void;
    /**
     * `/api/v1/condition_cleaned`'s answer as JSON.
     */
    cleaned(product_bits: Uint32Array, reactant_bits: Uint32Array, n_conditions: number): string;
    /**
     * The eighteen combinations before they are named, as JSON: each the
     * five indices, the temperature and the score. What a comparison reads.
     */
    combos(product_bits: Uint32Array, reactant_bits: Uint32Array): string;
    /**
     * `meta_json`: the model's meta.json. `weights`: its weights.bin as a
     * Float32Array, which is copied into this module's memory once and
     * kept as that copy.
     */
    constructor(meta_json: string, weights: Float32Array);
    /**
     * `/api/v1/condition_uncleaned`'s answer as JSON, from the on bits of
     * the product's and the reactants' fingerprints.
     */
    uncleaned(product_bits: Uint32Array, reactant_bits: Uint32Array, n_conditions: number, with_smiles: boolean, return_scores: boolean): string;
    readonly fingerprintLen: number;
}

export type InitInput = RequestInfo | URL | Response | BufferSource | WebAssembly.Module;

export interface InitOutput {
    readonly memory: WebAssembly.Memory;
    readonly __wbg_recommender_free: (a: number, b: number) => void;
    readonly recommender_cleaned: (a: number, b: number, c: number, d: number, e: number, f: number) => [number, number, number, number];
    readonly recommender_combos: (a: number, b: number, c: number, d: number, e: number) => [number, number, number, number];
    readonly recommender_fingerprintLen: (a: number) => number;
    readonly recommender_new: (a: number, b: number, c: number, d: number) => [number, number, number];
    readonly recommender_uncleaned: (a: number, b: number, c: number, d: number, e: number, f: number, g: number, h: number) => [number, number, number, number];
    readonly __wbindgen_externrefs: WebAssembly.Table;
    readonly __wbindgen_malloc: (a: number, b: number) => number;
    readonly __externref_table_dealloc: (a: number) => void;
    readonly __wbindgen_free: (a: number, b: number, c: number) => void;
    readonly __wbindgen_realloc: (a: number, b: number, c: number, d: number) => number;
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
