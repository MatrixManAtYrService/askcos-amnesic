/* tslint:disable */
/* eslint-disable */

export class Predictor {
    free(): void;
    [Symbol.dispose](): void;
    /**
     * How much room each of the three cuts had, as JSON: for a comparison.
     */
    margins(model: string, graph_json: string): string;
    /**
     * The models held, as a JSON list of names.
     */
    models(): string;
    /**
     * `meta_json`: the models' meta.json. `weights`: their weights.bin as a
     * Float32Array, which is copied into this module's memory once and
     * kept as that copy.
     */
    constructor(meta_json: string, weights: Float32Array);
    /**
     * The candidates to write out, best first, as JSON: each
     * `{ candidate, edits: [[atom, atom, bond], ...], score }`.
     */
    rank(model: string, graph_json: string): string;
}

/**
 * The service's answer for one request, as JSON, from what `rank` picked,
 * the molecules the editing wrote for each of those (`products_json`, a
 * list of lists of SMILES), and what RDKit makes of each of those
 * molecules (`fragments_json`: SMILES to `[canonical, weight]` or null).
 */
export function answer(reactants: string, picked_json: string, products_json: string, fragments_json: string): string;

export type InitInput = RequestInfo | URL | Response | BufferSource | WebAssembly.Module;

export interface InitOutput {
    readonly memory: WebAssembly.Memory;
    readonly __wbg_predictor_free: (a: number, b: number) => void;
    readonly answer: (a: number, b: number, c: number, d: number, e: number, f: number, g: number, h: number) => [number, number, number, number];
    readonly predictor_margins: (a: number, b: number, c: number, d: number, e: number) => [number, number, number, number];
    readonly predictor_models: (a: number) => [number, number];
    readonly predictor_new: (a: number, b: number, c: number, d: number) => [number, number, number];
    readonly predictor_rank: (a: number, b: number, c: number, d: number, e: number) => [number, number, number, number];
    readonly __wbindgen_externrefs: WebAssembly.Table;
    readonly __wbindgen_malloc: (a: number, b: number) => number;
    readonly __wbindgen_realloc: (a: number, b: number, c: number, d: number) => number;
    readonly __externref_table_dealloc: (a: number) => void;
    readonly __wbindgen_free: (a: number, b: number, c: number) => void;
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
