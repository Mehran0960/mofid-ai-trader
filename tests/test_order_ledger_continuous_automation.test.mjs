import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const worker = await readFile(
  new URL("../cloudflare/mofid-order-ledger/index.mjs", import.meta.url),
  "utf8"
);

function section(start, end) {
  const a = worker.indexOf(start);
  const b = worker.indexOf(end, a);
  assert.notEqual(a, -1, "section start must exist: " + start);
  assert.notEqual(b, -1, "section end must exist: " + end);
  return worker.slice(a, b);
}

assert.match(
  worker,
  /continuous_automation_enabled INTEGER NOT NULL DEFAULT 0 CHECK \(continuous_automation_enabled IN \(0,1\)\)/,
  "persistent automation must default OFF for fresh Durable Objects"
);
assert.match(
  worker,
  /ALTER TABLE system_control ADD COLUMN continuous_automation_enabled INTEGER NOT NULL DEFAULT 0/,
  "existing production Durable Objects must migrate with automation OFF"
);

const enable = section("async enableContinuousAutomation(input)", "async disableContinuousAutomation(input)");
assert.match(enable, /ENABLE_CONTINUOUS_MOFID_AUTOMATION/);
assert.match(enable, /ACTIVE_FILTER_PROFILE_MISMATCH/);
assert.match(enable, /ACTIVE_FILTER_PROFILE_NOT_CONTINUOUS_ORDER_READY/);
assert.match(enable, /AMBIGUOUS_ORDER_STATE_BLOCKS_CONTINUOUS_AUTOMATION/);
assert.match(enable, /continuous_automation_enabled = 1, live_submission_enabled = 0, global_kill_switch_active = 1/);
assert.match(enable, /first_order_not_submitted: true/);

const disable = section("async disableContinuousAutomation(input)", "async armContinuousExecution(input)");
assert.match(disable, /DISABLE_CONTINUOUS_MOFID_AUTOMATION/);
assert.match(disable, /continuous_automation_enabled = 0, live_submission_enabled = 0, global_kill_switch_active = 1/);
assert.match(disable, /broker_orders_cancelled: false/);

const renew = section("async armContinuousExecution(input)", "async armExecution(input)");
assert.match(renew, /CONTINUOUS_AUTOMATION_NOT_ENABLED/);
assert.match(renew, /ACTIVE_FILTER_PROFILE_MISMATCH/);
assert.match(renew, /AMBIGUOUS_ORDER_STATE_BLOCKS_CONTINUOUS_AUTOMATION/);
assert.match(renew, /live_submission_enabled = 1, global_kill_switch_active = 0, live_until = \?/);
assert.match(renew, /CONTINUOUS_EXECUTION_LEASE_RENEWED/);

const leaseExpiry = section("async expireLiveExecutionLease()", "async scheduleNextExpiry()");
assert.match(leaseExpiry, /EXECUTION_LEASE_EXPIRED/);
assert.match(leaseExpiry, /live_submission_enabled = 0, global_kill_switch_active = 1, live_until = NULL/);
assert.doesNotMatch(leaseExpiry, /continuous_automation_enabled = 0/);
const alarm = section("async alarm()", "async getStatus()");
assert.match(alarm, /expireLiveExecutionLease/);
const status = section("async getStatus()", "async listProfiles()");
assert.match(status, /await this\.expireLiveExecutionLease\(\)/);
assert.match(status, /SELECT live_submission_enabled, global_kill_switch_active, continuous_automation_enabled/);
assert.match(status, /continuous_automation_enabled: control\.continuous_automation_enabled === 1/);

const begin = section("async beginSubmission(input)", "async recordBrokerResult(input)");
assert.match(begin, /const liveUntilMs = typeof control\.live_until === "string" \? Date\.parse\(control\.live_until\) : NaN/);
assert.match(begin, /!Number\.isFinite\(liveUntilMs\)/);

const manualArm = section("async armExecution(input)", "async disarmExecution(input)");
assert.match(manualArm, /CONTINUOUS_AUTOMATION_ENABLED_USE_LEASE_RENEWAL/);

const disarm = section("async disarmExecution(input)", "async beginSubmission(input)");
assert.match(disarm, /continuous_automation_enabled = 0/);
assert.match(disarm, /global_kill_switch_active = 1/);

const activationStart = worker.indexOf("async activateProfile(input)");
const activationEnd = worker.indexOf("async reserveIntent(input)", activationStart);
const activation = worker.slice(activationStart, activationEnd);
assert.match(activation, /continuous_automation_enabled = 0/);
assert.match(activation, /global_kill_switch_active = 1/);

assert.match(worker, /url\.pathname === "\/v1\/automation\/enable"/);
assert.match(worker, /url\.pathname === "\/v1\/automation\/disable"/);
assert.match(worker, /url\.pathname === "\/v1\/automation\/renew"/);
assert.match(
  worker,
  /!\["schedule", "workflow_dispatch"\]\.includes\(claims\.event_name\)/,
  "push events must not be allowed to renew a broker execution lease"
);
assert.match(
  worker,
  /deploy-mofid-order-ledger\.yml@refs\/heads\/main/,
  "the post-deploy read-only verifier must use an allowed OIDC workflow identity"
);

console.log("continuous automation ledger safety contract: OK");
