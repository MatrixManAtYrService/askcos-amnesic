/* tslint:disable */
/* eslint-disable */

export class TemplateSet {
    free(): void;
    [Symbol.dispose](): void;
    /**
     * `jsonl`: the model's templates.jsonl.
     */
    constructor(jsonl: string);
    /**
     * Upstream's per-product result, as a JSON string.
     *
     * `options_json`: `{max_num_templates?, max_cum_prob?, attribute_filter?}`.
     * `run(reactionSmarts, productSmiles)` must return an array of precursor
     * SMILES, and may throw to have the template skipped.
     */
    predict(smiles: string, logits: Float32Array, options_json: string, run: Function): string;
    readonly length: number;
}

export type InitInput = RequestInfo | URL | Response | BufferSource | WebAssembly.Module;

export interface InitOutput {
    readonly memory: WebAssembly.Memory;
    readonly __wbg_templateset_free: (a: number, b: number) => void;
    readonly templateset_length: (a: number) => number;
    readonly templateset_new: (a: number, b: number) => [number, number, number];
    readonly templateset_predict: (a: number, b: number, c: number, d: number, e: number, f: number, g: number, h: any) => [number, number, number, number];
    readonly __wbindgen_malloc: (a: number, b: number) => number;
    readonly __wbindgen_realloc: (a: number, b: number, c: number, d: number) => number;
    readonly __wbindgen_exn_store: (a: number) => void;
    readonly __externref_table_alloc: () => number;
    readonly __wbindgen_externrefs: WebAssembly.Table;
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
