async function load() {
  const id = new URLSearchParams(location.search).get('company');
  const response = await fetch(id ? '/companies/' + encodeURIComponent(id) : '/companies');
  const data = await response.json();
  const status = document.querySelector('#status');
  status.textContent = response.ok ? (id ? data.company : data.companies.length + ' companies') : data.detail;
  const list = document.querySelector('#assessments');
  for (const row of data.companies || []) {
    const link = document.createElement('a');
    link.href = '/?company=' + row.id;
    link.textContent = [row.company, row.primary.fit || row.status, row.opportunity_count].join(' · ');
    list.append(link, document.createElement('br'));
  }
  for (const item of data.opportunities || []) {
    const p = document.createElement('p');
    p.textContent = [item.dataset, item.fit, item.confidence, item.rationale, item.follow_up].join(' · ');
    list.append(p);
  }
}
load().catch(() => { document.querySelector('#status').textContent = 'Results unavailable.'; });
