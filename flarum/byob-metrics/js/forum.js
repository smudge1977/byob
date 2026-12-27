(function () {
  const app = flarum.reg.get('core', 'forum/app');
  const extend = flarum.reg.get('core', 'common/extend').extend;
  const CommentPost = flarum.reg.get('core', 'forum/components/CommentPost');
  const IndexPage = flarum.reg.get('core', 'forum/components/IndexPage');
  const DiscussionPage = flarum.reg.get('core', 'forum/components/DiscussionPage');
  const setRoute = flarum.reg.get('core', 'common/utils/setRouteWithForcedRefresh');
  const tr = (key) => app.translator.trans('byob-run-metrics.forum.' + key);

  const Filter = {
    oninit(vnode) {
      this.values = {};
      this.results = null;
      this.offset = 0;
      this.serial = 0;
      if (!vnode.attrs.discussion) {
        const filter = app.search.state.params().filter || {};
        if (filter.byob) {
          try {
            this.values = JSON.parse(filter.byob);
            if (!this.values || typeof this.values !== 'object' || Array.isArray(this.values)) throw new SyntaxError();
          } catch (error) {
            this.values = {};
            this.error = tr('invalid_filter');
          }
        }
      }
    },
    search(discussion, criteria, offset) {
      const serial = ++this.serial;
      this.loading = true;
      this.error = null;
      this.offset = offset;
      app.store.find('posts', {
        filter: { discussion: discussion.id(), byob: JSON.stringify(criteria) },
        include: 'discussion,user',
        page: { limit: 20, offset },
      }).then((posts) => {
        if (serial !== this.serial) return;
        this.results = posts;
        this.hasNext = !!posts.payload?.links?.next;
      }).catch(() => {
        if (serial === this.serial) this.error = tr('failed');
      }).finally(() => {
        if (serial === this.serial) this.loading = false;
        m.redraw();
      });
    },
    view(vnode) {
      const discussion = vnode.attrs.discussion;
      const field = (name, label, type) => m('label', [
        tr(label),
        m('input.FormControl', {
          name, type, min: type === 'number' ? 0 : undefined,
          step: type === 'number' ? 1 : undefined,
          value: this.values[name] ?? '',
          oninput: (event) => { this.values[name] = event.target.value; },
        }),
      ]);
      const apply = (event) => {
        event.preventDefault();
        const criteria = {};
        for (const key of ['model', 'prompt']) {
          if (this.values[key]) criteria[key] = this.values[key];
        }
        for (const key of ['minTokens', 'maxTokens']) {
          if (this.values[key] !== undefined && this.values[key] !== '') {
            const value = Number(this.values[key]);
            if (!Number.isSafeInteger(value) || value < 0) {
              this.error = tr('invalid_range');
              return;
            }
            criteria[key] = value;
          }
        }
        if (criteria.minTokens !== undefined && criteria.maxTokens !== undefined && criteria.minTokens > criteria.maxTokens) {
          this.error = tr('invalid_range');
          return;
        }
        this.error = null;
        if (discussion) {
          this.criteria = criteria;
          this.search(discussion, criteria, 0);
        } else {
          const params = app.search.state.params();
          const filter = { ...params.filter };
          if (Object.keys(criteria).length) filter.byob = JSON.stringify(criteria);
          else delete filter.byob;
          setRoute(app.route('index', { ...params, filter, page: undefined }));
        }
      };
      return m('details.ByobFilter', [
        m('summary', tr('filter')),
        m('form', { onsubmit: apply }, [
          field('model', 'model_filter', 'text'),
          field('prompt', 'prompt_filter', 'text'),
          field('minTokens', 'min_tokens', 'number'),
          field('maxTokens', 'max_tokens', 'number'),
          m('button.Button', { type: 'submit', disabled: this.loading }, tr('apply')),
          m('button.Button', { type: 'button', onclick: () => { this.serial++; this.loading = false; this.values = {}; this.results = null; this.error = null; if (!discussion) apply({ preventDefault() {} }); } }, tr('clear')),
        ]),
        this.error ? m('p', { role: 'alert' }, this.error) : null,
        this.results === null ? null : m('div', [
          m('strong', tr('results')),
          this.results.length ? m('ul', this.results.map((post) => m('li', m('a', { href: app.route.post(post) }, '#' + post.number())))) : m('p', tr('no_results')),
          this.offset > 0 ? m('button.Button', { disabled: this.loading, onclick: () => this.search(discussion, this.criteria, Math.max(0, this.offset - 20)) }, tr('previous')) : null,
          this.hasNext ? m('button.Button', { disabled: this.loading, onclick: () => this.search(discussion, this.criteria, this.offset + 20) }, tr('next')) : null,
        ]),
      ]);
    },
  };

  app.initializers.add('byob-run-metrics', function () {
    extend(CommentPost.prototype, 'footerItems', function (items) {
      const post = this.attrs.post;
      const run = post.attribute('byobRun');
      if (!run) return;
      const count = (value) => value == null ? tr('unavailable') : value.toLocaleString();
      items.add('byobRun', m('details.ByobRun', [
        m('summary', tr('details')),
        m('div', [tr('model'), ': ', run.model]),
        m('div', [tr('tokens'), ': ', count(run.totalTokens), ' (', tr('input'), ' ', count(run.inputTokens), ', ', tr('output'), ' ', count(run.outputTokens), ')']),
        m('div', [tr('run_time'), ': ', count(run.totalRunTimeSeconds)]),
        m('div', [tr('prompt'), ': ', m('span', run.prompt)]),
        m('div', [tr('log_name'), ': ', run.logName]),
      ]));
    });
    extend(IndexPage.prototype, 'contentItems', function (items) {
      items.add('byobFilter', m(Filter), 95);
    });
    extend(DiscussionPage.prototype, 'sidebarItems', function (items) {
      if (this.discussion) items.add('byobFilter', m(Filter, { discussion: this.discussion }));
    });
  });
})();

module.exports = {};
