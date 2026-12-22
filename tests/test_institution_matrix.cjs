const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {strict: assert} = require('node:assert');
const {createHash} = require('node:crypto');
const read = (path) => readFileSync(path, 'utf8');

test('both matrices consume the same registry; disclosure merges disjoint publisher rows', async () => {
  const source = read('docs/observatory/atlas/matrix.js');
  const {combineDisclosure} = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
  const registry = JSON.parse(read('docs/observatory/atlas/institution-display.json'));
  assert.equal(registry.registry_sha256, createHash('sha256').update(read('data/taxonomy/frontier_institutions.yaml')).digest('hex'));
  const aliases = new Map([['Zhipu AI', {institution_id: 'zhipu_ai', publisher: 'Zhipu AI (Z.ai / GLM)'}],
                           ['Z.ai', {institution_id: 'zhipu_ai', publisher: 'Zhipu AI (Z.ai / GLM)'}]]);
  const sample = {disclosure_tier: 'tier_1', domain: 'algorithm', N: 3, observed: 1, unknown: 2, not_applicable: 0};
  const result = combineDisclosure([{...sample, organization: 'Zhipu AI'}, {...sample, organization: 'Z.ai'}], aliases);
  assert.deepEqual(result, [{...sample, organization: 'Zhipu AI (Z.ai / GLM)', N: 6, observed: 2, unknown: 4}]);
  assert.equal(registry.publishers['Zhipu AI'].institution_id, 'zhipu_ai');
  assert.match(source, /design\(current, data, ctx, open, labels\)/);
  assert.match(source, /disclosure\(current, data.statistics, labels\)/);
});
