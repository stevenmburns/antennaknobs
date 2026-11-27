// v1 JSON <-> a Blockly workspace (prototype, blocks-ui-proto). Every field
// goes through lib/blocks' blockFields / blockFromFields, the functions the
// outline editor edits with, so both editors hold one program. Blockly's own
// JSON is used only as the transport that builds a workspace; it is never
// stored or posted. What a block's fields do not show (its id, the v1 feed
// fields) rides in the Blockly block's `data` and comes back untouched.
//
// Blockly itself is passed in, never imported here at run time, so this
// module costs the main chunk nothing: the editor loads `blockly/core` on
// first open.

import type * as BlocklyNS from "blockly/core";
import {
  BLOCK_SPECS,
  blockFields,
  blockFromFields,
  blockKey,
  newBlock,
  normalizeParam,
  SPEC,
  type Block,
  type BlockSpec,
  type Param,
  type Program,
} from "../../lib/blocks";

export type Blockly = typeof BlocklyNS;

const PREFIX = "ak_";
const UNIT_NONE = "plain";
const UNITS = ["m", "λ", "°", UNIT_NONE];
export const GROUP_STYLE: Record<BlockSpec["group"], string> = {
  Parameters: "ak_param_blocks",
  Points: "ak_point_blocks",
  Wires: "ak_wire_blocks",
  Transforms: "ak_transform_blocks",
  Repeat: "ak_repeat_blocks",
  Material: "ak_material_blocks",
};

/** Register the program's block types with Blockly, once. */
export function defineBlocks(B: Blockly): void {
  if (B.Blocks[`${PREFIX}design`]) return;
  B.Blocks[`${PREFIX}design`] = {
    init(this: BlocklyNS.Block) {
      this.appendDummyInput()
        .appendField("design")
        .appendField(new B.FieldTextInput("Design"), "NAME")
        .appendField("at")
        .appendField(new B.FieldTextInput("14"), "FREQ")
        .appendField("MHz");
      this.appendStatementInput("PARAMS").setCheck("param").appendField("knobs");
      this.appendStatementInput("BODY").setCheck("stmt").appendField("build");
      this.setStyle("ak_design_blocks");
      this.setDeletable(false);
    },
  };
  B.Blocks[`${PREFIX}param`] = {
    init(this: BlocklyNS.Block) {
      this.appendDummyInput()
        .appendField("param")
        .appendField(new B.FieldTextInput("k"), "name")
        .appendField("=")
        .appendField(new B.FieldTextInput("1"), "value")
        .appendField(new B.FieldDropdown(UNITS.map((u) => [u, u])), "unit")
        .appendField("from")
        .appendField(new B.FieldTextInput(""), "min")
        .appendField("to")
        .appendField(new B.FieldTextInput(""), "max");
      this.setPreviousStatement(true, "param");
      this.setNextStatement(true, "param");
      this.setStyle(GROUP_STYLE.Parameters);
      this.setTooltip("A knob: its value, and the slider's range.");
    },
  };
  for (const spec of BLOCK_SPECS) {
    B.Blocks[PREFIX + spec.kind] = {
      init(this: BlocklyNS.Block) {
        const row = this.appendDummyInput().appendField(spec.label);
        for (const fs of spec.fields) {
          if (fs.label) row.appendField(fs.label);
          row.appendField(
            fs.kind === "choice"
              ? new B.FieldDropdown(fs.choices!.map((c) => [c, c]))
              : new B.FieldTextInput(""),
            fs.key,
          );
        }
        if (spec.body) this.appendStatementInput("BODY").setCheck("stmt");
        this.setPreviousStatement(true, "stmt");
        this.setNextStatement(true, "stmt");
        this.setStyle(GROUP_STYLE[spec.group]);
        this.setTooltip(spec.hint);
      },
    };
  }
}

type State = Record<string, unknown>;

function chain(states: State[]): State | undefined {
  let next: State | undefined;
  for (let i = states.length - 1; i >= 0; i--) {
    next = next ? { ...states[i], next: { block: next } } : states[i];
  }
  return next;
}

function blockState(b: Block): State {
  const { fields, hidden } = blockFields(b);
  const s: State = { type: PREFIX + b.block, fields, data: JSON.stringify(hidden) };
  if (SPEC[b.block]?.body && b.body?.length) {
    s.inputs = { BODY: { block: chain(b.body.map(blockState)) } };
  }
  return s;
}

function paramState(p: Param): State {
  const { name, value, unit, min, max, ...hidden } = p;
  return {
    type: `${PREFIX}param`,
    fields: {
      name,
      value: String(value),
      unit: unit ? unit : UNIT_NONE,
      min: min === undefined ? "" : String(min),
      max: max === undefined ? "" : String(max),
    },
    data: JSON.stringify(hidden),
  };
}

/** Replace the workspace's contents with `program`, without firing events. */
export function loadProgram(B: Blockly, ws: BlocklyNS.Workspace, program: Program): void {
  const { name, freq_mhz, params, body, ...rest } = program;
  const inputs: State = {};
  const ps = chain((params ?? []).map(paramState));
  const bs = chain(body.map(blockState));
  if (ps) inputs.PARAMS = { block: ps };
  if (bs) inputs.BODY = { block: bs };
  const design: State = {
    type: `${PREFIX}design`,
    x: 16,
    y: 16,
    deletable: false,
    fields: { NAME: name, FREQ: String(freq_mhz) },
    data: JSON.stringify({ hadParams: params !== undefined, rest }),
    inputs,
  };
  B.Events.disable();
  try {
    B.serialization.workspaces.load({ blocks: { languageVersion: 0, blocks: [design] } }, ws);
  } finally {
    B.Events.enable();
  }
}

export type ReadBack = {
  program: Program;
  /** Blockly block id -> the server's key for it (its id or pointer). */
  keyOf: Map<string, string>;
  blocklyIdOf: Map<string, string>;
};

function hiddenOf(b: BlocklyNS.Block): Record<string, unknown> {
  try {
    return b.data ? (JSON.parse(b.data) as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/** The program the workspace holds: the design block's knobs and body.
 *  Blocks left loose on the canvas are not part of it. */
export function readProgram(ws: BlocklyNS.Workspace): ReadBack | null {
  const design = ws.getTopBlocks(true).find((b) => b.type === `${PREFIX}design`);
  if (!design) return null;
  const keyOf = new Map<string, string>();
  const blocklyIdOf = new Map<string, string>();

  const readBody = (first: BlocklyNS.Block | null, prefix: string): Block[] => {
    const out: Block[] = [];
    for (let b = first; b; b = b.getNextBlock()) {
      const kind = b.type.slice(PREFIX.length);
      const spec = SPEC[kind];
      if (!spec) continue;
      const pointer = `${prefix}/body/${out.length}`;
      const fields: Record<string, string> = {};
      for (const fs of spec.fields) fields[fs.key] = String(b.getFieldValue(fs.key) ?? "");
      const inner = spec.body ? readBody(b.getInputTargetBlock("BODY"), pointer) : undefined;
      const blk = blockFromFields(kind, fields, hiddenOf(b), inner);
      const key = blockKey(blk, pointer);
      keyOf.set(b.id, key);
      blocklyIdOf.set(key, b.id);
      out.push(blk);
    }
    return out;
  };

  const params: Param[] = [];
  for (let b = design.getInputTargetBlock("PARAMS"); b; b = b.getNextBlock()) {
    const unit = String(b.getFieldValue("unit"));
    const p = normalizeParam({
      ...(hiddenOf(b) as Partial<Param>),
      name: String(b.getFieldValue("name")),
      value: String(b.getFieldValue("value")),
      unit: unit === UNIT_NONE ? "" : unit,
      min: String(b.getFieldValue("min")),
      max: String(b.getFieldValue("max")),
    });
    const key = p.id ?? `/params/${params.length}`;
    keyOf.set(b.id, key);
    blocklyIdOf.set(key, b.id);
    params.push(p);
  }
  const meta = hiddenOf(design) as { hadParams?: boolean; rest?: Partial<Program> };
  const freqText = String(design.getFieldValue("FREQ"));
  const freq = Number(freqText);
  const program: Program = {
    ...(meta.rest ?? {}),
    block: "design",
    name: String(design.getFieldValue("NAME")),
    freq_mhz: freqText.trim() && Number.isFinite(freq) ? freq : freqText,
    body: readBody(design.getInputTargetBlock("BODY"), ""),
  };
  if (params.length || meta.hadParams) program.params = params;
  const dkey = program.id ?? "/";
  keyOf.set(design.id, dkey);
  blocklyIdOf.set(dkey, design.id);
  return { program, keyOf, blocklyIdOf };
}

/** The toolbox: the palette in the design note's groups. */
export function toolbox(): BlocklyNS.utils.toolbox.ToolboxDefinition {
  const groups = new Map<string, string[]>();
  groups.set("Parameters", [`${PREFIX}param`]);
  for (const s of BLOCK_SPECS) {
    if (s.kind === "mirror_point") continue;
    const list = groups.get(s.group) ?? [];
    list.push(PREFIX + s.kind);
    groups.set(s.group, list);
  }
  return {
    kind: "categoryToolbox",
    contents: [...groups].map(([name, types]) => ({
      kind: "category",
      name,
      categorystyle: GROUP_STYLE[name as BlockSpec["group"]].replace("_blocks", "_category"),
      // A new block opens with the outline's newBlock values, so it reads
      // the same in either editor.
      contents: types.map((type) => {
        const kind = type.slice(PREFIX.length);
        return SPEC[kind]
          ? { kind: "block", type, fields: blockFields(newBlock(kind)).fields }
          : { kind: "block", type };
      }),
    })),
  };
}
