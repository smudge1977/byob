const extensions = {};
const calls = [];
class CommentPost {}
class IndexPage {}
class DiscussionPage {}
const translate = (key) => key;
const route = (name, params) => ({ name, params });
route.post = (post) => '/post/' + post.id();
const app = {
  initializers: { add: (name, callback) => callback() },
  translator: { trans: translate },
  forum: { attribute: () => '/api' },
  search: { state: { params: () => ({ filter: {} }) } },
  route,
};
const modules = {
  'forum/app': app,
  'common/extend': { extend: (prototype, name, callback) => { extensions[name + ':' + prototype.constructor.name] = callback; } },
  'forum/components/CommentPost': CommentPost,
  'forum/components/IndexPage': IndexPage,
  'forum/components/DiscussionPage': DiscussionPage,
  'common/utils/setRouteWithForcedRefresh': (url) => calls.push(url),
};
globalThis.flarum = { reg: { get: (namespace, name) => modules[name] } };
globalThis.m = (tag, attrs, children) => {
  if (Array.isArray(attrs)) return { tag, attrs: {}, children: attrs };
  return { tag, attrs: attrs || {}, children: children || [] };
};
m.redraw = () => {};
function assert(value, message) { if (!value) throw new Error(message); }

eval(source);

let panel;
extensions['footerItems:CommentPost'].call({
  attrs: { post: { id: () => '7', attribute: () => ({
    model: 'test-model', prompt: 'opening', inputTokens: 10, outputTokens: 3,
    totalTokens: 13, totalRunTimeSeconds: 42, logName: 'run-test.jsonl',
  }) } },
}, { add: (name, value) => { panel = value; } });
assert(panel.tag === 'details.ByobRun', 'missing run details');
assert(panel.children[3].children[2] === '42', 'incorrect total run time');
assert(panel.children[5].tag === 'div' && panel.children[5].children[2] === 'run-test.jsonl', 'incorrect local log name');

extensions['footerItems:CommentPost'].call({
  attrs: { post: { attribute: () => ({ model: 'old', prompt: '', logName: 'run-old.jsonl' }) } },
}, { add: (name, value) => { panel = value; } });
assert(panel.children[3].children[2] === 'byob-run-metrics.forum.unavailable', 'missing run time should be unavailable');

let filter;
extensions['contentItems:IndexPage'].call({}, { add: (name, value) => { filter = value.tag; } });
const state = {};
filter.oninit.call(state, { attrs: {} });
const view = filter.view.call(state, { attrs: {} });
const form = view.children[1];
const modelInput = form.children[0].children[1];
const minInput = form.children[2].children[1];
modelInput.attrs.oninput({ target: { value: 'test-model' } });
minInput.attrs.oninput({ target: { value: '13' } });
form.attrs.onsubmit({ preventDefault() {} });
const criteria = JSON.parse(calls[0].params.filter.byob);
assert(criteria.model === 'test-model' && criteria.minTokens === 13, 'incorrect filter criteria');
assert(typeof extensions['sidebarItems:DiscussionPage'] === 'function', 'missing discussion filter');
