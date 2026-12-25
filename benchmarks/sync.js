// Control plane capacity: how many worker polls per second can one replica serve?
import http from 'k6/http';
import { check } from 'k6';
import exec from 'k6/execution';

export const options = {
  scenarios: { sync: { executor: 'ramping-arrival-rate', startRate: 50, timeUnit: '1s', preAllocatedVUs: 100, maxVUs: 400,
    stages: JSON.parse(__ENV.STAGES || '[{"target":50,"duration":"10s"}]') } },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};
const headers = { Authorization: `Bearer ${__ENV.TOKEN}`, 'Content-Type': 'application/json' };

export default function () {
  const worker = exec.scenario.iterationInTest % 500;         // 500 distinct workers
  const boot = `00000000-0000-4000-8000-${String(worker).padStart(12, '0')}`;
  const reply = http.post(`${__ENV.URL}/v1/agent/sync`, JSON.stringify({
    boot_id: boot, service: 'checkout', release: 'v1', python: '3.14', states: {}, counters: {}, targets: [] }), { headers });
  check(reply, { ok: (r) => r.status === 200 });
}
