import http from 'k6/http';
import { check } from 'k6';

export const options = {
  scenarios: {
    checkout: {
      executor: 'constant-arrival-rate', rate: Number(__ENV.RATE || 300), timeUnit: '1s',
      duration: __ENV.DURATION || '15s', preAllocatedVUs: 40, maxVUs: 120,
    },
  },
  thresholds: { checks: ['rate==1'], dropped_iterations: ['count==0'] },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

export default function () {
  const reply = http.post(`${__ENV.URL}/api/checkout`, null, { headers: { 'x-subject': 'guest' } });
  check(reply, { accepted: (r) => r.status === 200 });
}
