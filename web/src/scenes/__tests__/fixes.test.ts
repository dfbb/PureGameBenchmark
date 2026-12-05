import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { LiveSocketClient } from "../../api/liveSocket.ts";
import { aggregateRunsFrontend, partitionByCoverage } from "../../pages/LeaderboardPage.ts";
import {
  buildBridgeEnvSignature,
  isBridgeMemberFailure,
} from "../bridge_lab.ts";
import { buildSokobanBoardSignature } from "../sokoban.ts";
import type { RunRecord, Snapshot } from "../../types.ts";

describe("Sokoban cross-level signature", () => {
  it("distinguishes levels with identical dimensions when walls or targets differ", () => {
    const base = {
      rows: 7,
      cols: 7,
      walls: [
        [0, 0],
        [0, 1],
      ] as [number, number][],
      targets: [[3, 3]] as [number, number][],
      boxes: [[2, 2]] as [number, number][],
      player: [1, 1] as [number, number],
    };
    const diffWalls = {
      ...base,
      walls: [
        [0, 0],
        [1, 2],
      ] as [number, number][],
    };
    const diffTargets = {
      ...base,
      targets: [[4, 4]] as [number, number][],
    };

    assert.notEqual(
      buildSokobanBoardSignature(base),
      buildSokobanBoardSignature(diffWalls),
    );
    assert.notEqual(
      buildSokobanBoardSignature(base),
      buildSokobanBoardSignature(diffTargets),
    );
  });
});

describe("Bridge Lab environment signature & stress color gating", () => {
  const baseState = {
    kind: "static",
    span_m: 12,
    deck_y: 0,
    water_y: -4,
    budget: 2500,
    nodes: [],
    fixed_members: [],
    submitted_members: [],
    supports: [],
    anchors: [],
    keepout_rects: [
      { id: "k1", label: "Zone", kind: "no_build", minX_m: 2, maxX_m: 8, minY_m: 1, maxY_m: 4 },
    ],
    build_bounds: { minX_m: 0, maxX_m: 12, minY_m: -3, maxY_m: 2 },
    vehicle_positions: [],
    leaf_angles: { main: 0 },
    docks: [{ id: "dock", x_m: 8, y_m: 4 }],
    passed: true,
    valid: true,
    cost: 1800,
    first_failure: null,
  };

  it("changes env signature when deck_y, build_bounds, keepout coords, or dock coords change", () => {
    const s0 = buildBridgeEnvSignature(baseState);
    assert.notEqual(s0, buildBridgeEnvSignature({ ...baseState, deck_y: 1.5 }));
    assert.notEqual(
      s0,
      buildBridgeEnvSignature({
        ...baseState,
        build_bounds: { minX_m: 0, maxX_m: 12, minY_m: -4, maxY_m: 2 },
      }),
    );
    assert.notEqual(
      s0,
      buildBridgeEnvSignature({
        ...baseState,
        keepout_rects: [
          { id: "k1", label: "Zone", kind: "no_build", minX_m: 3, maxX_m: 8, minY_m: 1, maxY_m: 4 },
        ],
      }),
    );
    assert.notEqual(
      s0,
      buildBridgeEnvSignature({
        ...baseState,
        docks: [{ id: "dock", x_m: 9, y_m: 5 }],
      }),
    );
  });

  it("never highlights passing bridge peak-stress member as failure red", () => {
    const passingState = {
      passed: true,
      first_failure: null,
    };
    const memberPeak = { id: "m1", stress_ratio: 0.72 };
    assert.equal(
      isBridgeMemberFailure(memberPeak, passingState, { type: "pass" }),
      false,
    );
    assert.equal(
      isBridgeMemberFailure(memberPeak, passingState, { type: "load_sweep" }),
      false,
    );

    const failingState = {
      passed: false,
      first_failure: { limit: { id: "m1", ratio: 0.99 } },
    };
    assert.equal(
      isBridgeMemberFailure(memberPeak, failingState, { type: "fail" }),
      true,
    );
    assert.equal(
      isBridgeMemberFailure({ id: "m2", stress_ratio: 1.08 }, passingState, {
        type: "load_sweep",
      }),
      true,
    );
  });
});

describe("Custom leaderboard frontend aggregation", () => {
  it("populates entry.games for heatmap & respects is_complete filtering", () => {
    const makeRun = (overrides: Partial<RunRecord>): RunRecord => ({
      run_id: "r1",
      batch_id: "b1",
      game_id: "sokoban",
      model: "model-a",
      llm_type: "openai_completion",
      thinking: "none",
      suite_type: "custom",
      suite_id: "custom-1",
      suite_version: "custom",
      rules_version: "1.0",
      game_file_hash: "gh1",
      suite_manifest_hash: "mh1",
      is_complete: true,
      started_at: "2026-12-05T01:00:00Z",
      finished_at: "2026-12-05T01:05:00Z",
      status: "complete",
      passed_count: 5,
      total_count: 9,
      weighted_score: 10,
      max_weighted_score: 18,
      total_input_tokens: 1000,
      cache_read_tokens: 0,
      cache_creation_tokens: 0,
      total_output_tokens: 200,
      total_tokens: 1200,
      total_duration_ms: 4000,
      total_steps: 20,
      truncated_levels: 0,
      ...overrides,
    });

    const runs = [
      makeRun({ run_id: "r_complete", model: "alpha", is_complete: true, weighted_score: 14 }),
      makeRun({ run_id: "r_partial", model: "beta", is_complete: false, weighted_score: 18 }),
    ];

    const completeOnly = aggregateRunsFrontend(runs.filter((r) => r.is_complete));
    assert.equal(completeOnly.length, 1);
    assert.equal(completeOnly[0].model, "alpha");
    assert.equal(completeOnly[0].games?.sokoban?.run_id, "r_complete");

    const withPartial = aggregateRunsFrontend(runs);
    assert.equal(withPartial.length, 2);
    assert.equal(withPartial[0].games?.sokoban?.run_id, "r_partial");
  });
});

describe("Official leaderboard partial-coverage isolation", () => {
  it("keeps models missing a cohort game off the full board and ranks them separately", () => {
    const run = (id: string, model: string, game_id: string, weighted_score: number): RunRecord => ({
      run_id: id,
      batch_id: "b1",
      game_id,
      model,
      llm_type: "openai_completion",
      thinking: "none",
      suite_type: "official",
      suite_id: "v0.1",
      suite_version: "v0.1",
      rules_version: "1.0",
      game_file_hash: `h_${game_id}`,
      suite_manifest_hash: "mh",
      is_complete: true,
      started_at: "2026-12-05T01:00:00Z",
      finished_at: "2026-12-05T01:05:00Z",
      status: "complete",
      passed_count: 5,
      total_count: 27,
      weighted_score,
      max_weighted_score: 54,
      total_input_tokens: 100,
      cache_read_tokens: 0,
      cache_creation_tokens: 0,
      total_output_tokens: 10,
      total_tokens: 110,
      total_duration_ms: 1000,
      total_steps: 5,
      truncated_levels: 0,
    });
    const entries = aggregateRunsFrontend([
      run("a1", "full-a", "sokoban", 10),
      run("a2", "full-a", "cube", 5),
      run("b1", "part-b", "sokoban", 50),
      run("c1", "part-c", "cube", 20),
    ]);
    // Mixed aggregation would rank part-b first by raw score.
    assert.equal(entries[0].model, "part-b");

    const split = partitionByCoverage(entries, ["sokoban", "cube"]);
    assert.deepEqual(
      split.full.map((e) => [e.rank, e.model]),
      [[1, "full-a"]],
    );
    assert.deepEqual(
      split.partial.map((e) => [e.rank, e.model]),
      [
        [1, "part-b"],
        [2, "part-c"],
      ],
    );
    // Single-game filter: every model covering that game is on the full board.
    const sokobanOnly = partitionByCoverage(entries, ["sokoban"]);
    assert.deepEqual(sokobanOnly.full.map((e) => e.model).sort(), ["full-a", "part-b"]);
  });
});

describe("LiveSocketClient level_started reset & interrupted batch handling", () => {
  it("signals reset=true on level_started and preserves interrupted status when common_level_keys is null", () => {
    const queuedCalls: Array<{ slotId: number; count: number; reset: boolean }> = [];
    const client = new LiveSocketClient({
      onFramesQueued: (slotId, frames, reset = false) => {
        queuedCalls.push({ slotId, count: frames.length, reset });
      },
    });

    const snap1: Snapshot = { schema_version: 1, game_id: "sokoban", state: { rows: 7, cols: 7 } };
    const snap2: Snapshot = { schema_version: 1, game_id: "sokoban", state: { rows: 8, cols: 8 } };

    client.ingestEnvelope({
      type: "batch_started",
      seq: 1,
      ts_ms: 100,
      payload: { batch_id: "b1", suite_type: "official", suite_id: "v0.1", games: ["sokoban"], models: [] },
    });
    client.ingestEnvelope({
      type: "level_started",
      seq: 2,
      ts_ms: 110,
      payload: { slot: 0, level_id: "sokoban-easy-01", snapshot: snap1 },
    });
    client.ingestEnvelope({
      type: "frame_emitted",
      seq: 3,
      ts_ms: 120,
      payload: { slot: 0, frames: [snap1, snap1] },
    });
    client.ingestEnvelope({
      type: "level_started",
      seq: 4,
      ts_ms: 130,
      payload: { slot: 0, level_id: "sokoban-easy-02", snapshot: snap2 },
    });
    client.ingestEnvelope({
      type: "batch_finished",
      seq: 5,
      ts_ms: 140,
      payload: { batch_id: "b1", status: "interrupted", interrupted: true, common_level_keys: null, ranking: [] },
    });

    assert.deepEqual(queuedCalls, [
      { slotId: 0, count: 1, reset: true },
      { slotId: 0, count: 2, reset: false },
      { slotId: 0, count: 1, reset: true },
    ]);
    assert.equal(client.getState().batch?.status, "interrupted");
    assert.equal(client.getState().batch?.common_level_keys, null);
  });
});
