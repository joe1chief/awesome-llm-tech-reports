const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const context = { window: {}, document: { addEventListener() {} }, URL };
vm.runInNewContext(readFileSync(path.join(__dirname, '../docs/js/app.js'), 'utf8'), context);
const { modelPdfUrl, pdfAnchor } = context.window.App;

test('archive, checked publisher endpoint, and versioned arXiv link all produce a PDF action', () => {
  const arxiv = 'https://arxiv.org/pdf/2611.30662v1';
  assert.match(modelPdfUrl({ file: '2026/minimax/M4.pdf', link: arxiv }), /main\/2026\/minimax\/M4\.pdf$/);
  assert.equal(modelPdfUrl({ pdf_url: 'https://allenai.org/papers/molmo3' }), 'https://allenai.org/papers/molmo3');
  assert.equal(modelPdfUrl({ link: 'https://arxiv.org/abs/2611.30662v1?tracking=1' }), arxiv);
  assert.equal(modelPdfUrl({ link: 'https://vendor.example/report.PDF?download=1' }), 'https://vendor.example/report.PDF?download=1');
  assert.equal(
    modelPdfUrl({ link: 'https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/blob/main/DeepSeek_V41_Tech_Report.pdf' }),
    'https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/resolve/main/DeepSeek_V41_Tech_Report.pdf'
  );
  assert.match(pdfAnchor({ link: arxiv }, ''), />PDF<\/a>/);
});

test('plain cards, HTML blob viewers and invalid URLs do not get misleading PDF buttons', () => {
  for (const link of [
    'https://huggingface.co/acme/model/blob/main/README.md',
    'https://github.com/acme/model/blob/main/report.pdf',
    'https://example.com/index?report=.pdf',
    'javascript:alert(1)',
    'https://user:pass@example.com/report.pdf',
  ]) assert.equal(pdfAnchor({ link }, ''), '');
  assert.equal(modelPdfUrl({ pdf_url: 'http://example.com/report.pdf' }), '');
  assert.equal(modelPdfUrl({ file: '2026/model/../file.pdf' }), '');
});
