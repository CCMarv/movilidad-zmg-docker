// Dashboard Movilidad ZMG: pinta todo a partir de la API. No hay datos ni reglas escritos aquí:
// zonas, categorías, cifras, pesos y umbrales llegan en la respuesta (ver "parametros").

const $ = id => document.getElementById(id);

let P = {etiquetas: {}};                          // parámetros de la última respuesta
const nombre = v => P.etiquetas[v] ?? v;          // texto para gráficas
const esc = v => String(v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const t = v => esc(nombre(v));                    // texto seguro para HTML
const n1 = v => Number(v).toFixed(1);
const signo = v => (v >= 0 ? '+' : '') + n1(v);
const b = v => `<strong>${v}</strong>`;
const lista = a => a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' y ' + a.at(-1);
const hhmm = h => h + ':00';
const miles = v => Number(v).toLocaleString('es-MX');
const plural = (n, uno, varios) => `${miles(n)} ${n === 1 ? uno : varios}`;
const suma = (a, f) => a.reduce((s, x) => s + f(x), 0);
const mayorDe = (a, f) => a.reduce((m, x) => f(x) > f(m) ? x : m);
const menorDe = (a, f) => a.reduce((m, x) => f(x) < f(m) ? x : m);
const mediana = a => {
  const o = [...a].sort((x, y) => x - y), m = o.length >> 1;
  return o.length % 2 ? o[m] : (o[m - 1] + o[m]) / 2;
};

// Paleta del reporte: un solo color de foco; el resto queda en contexto.
const FOCO = '#b22222', SECUNDARIO = '#1f4e79', NEUTRO = '#5a6473', CONTEXTO = '#a7b1bd';
const COLOR_SEV = ['#a9c6de', '#5b8db8', '#1f4e79'];   // ordinal: de menor a mayor severidad
const colorSev = s => COLOR_SEV[Math.min(P.severidades.indexOf(s), COLOR_SEV.length - 1)] ?? CONTEXTO;
const REINTENTO_SEG = 10;                              // solo si aún no hay respuesta de la API

async function api(ruta, opciones) {
  const r = await fetch(ruta, opciones);
  const cuerpo = await r.json().catch(() => null);
  if (!r.ok) {
    const d = cuerpo?.detail;
    throw new Error(Array.isArray(d) ? d.map(e => `${e.loc.at(-1)}: ${e.msg}`).join(' · ') : d || `Error ${r.status}`);
  }
  return cuerpo;
}

Chart.defaults.maintainAspectRatio = false;
Chart.defaults.color = NEUTRO;
Chart.defaults.borderColor = 'rgba(0,0,0,.08)';        // cuadrícula tenue
const graficas = {};
function grafica(id, config) {
  graficas[id]?.destroy();
  graficas[id] = new Chart($(id), config);
}

function tabla(id, encabezados, filas) {
  $(id).innerHTML = `<thead><tr>${encabezados.map(h => `<th>${h}</th>`).join('')}</tr></thead>
    <tbody>${filas.map(f => `<tr>${f.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody>`;
}

const fecha = (s, opciones = {day: 'numeric', month: 'short', year: 'numeric'}) => new Date(s + 'T00:00:00').toLocaleDateString('es-MX', opciones);
const periodo = k => k.fecha_min === k.fecha_max ? fecha(k.fecha_min) : `${fecha(k.fecha_min)} – ${fecha(k.fecha_max)}`;

const rangoHoras = d => {
  const h = d.horas.map(x => x.hora);
  const [min, max] = [Math.min(...h), Math.max(...h)];
  return Array.from({length: max - min + 1}, (_, i) => min + i);
};
// Agrupa horas consecutivas: [a, a+1, c] -> [[a, a+1], [c, c]]
function grupos(horas) {
  const g = [];
  [...horas].sort((x, y) => x - y).forEach(h => {
    const u = g.at(-1);
    if (u && h === u[1] + 1) u[1] = h; else g.push([h, h]);
  });
  return g;
}
const tramos = horas => grupos(horas).map(([x, y]) => x === y ? x : `${x}–${y}`).join(', ');
const franjas = horas => lista(grupos(horas).map(([x, y]) => `${hhmm(x)}–${y}:59`));
// Hora pico (definida en el backend): cuánto reúne y si los datos aún la respaldan.
function horaPico(d) {
  const dentro = d.horas.filter(x => P.horas_pico.includes(x.hora));
  const menor = dentro.length ? Math.min(...dentro.map(x => x.incidentes)) : 0;
  const superan = d.horas.filter(x => !P.horas_pico.includes(x.hora) && x.incidentes > menor * (1 + P.holgura_pico));
  return {maxima: mayorDe(d.horas, x => x.incidentes), horas: P.horas_pico, pct: d.kpis.pct_hora_pico,
    aviso: superan.length ? ` Conviene revisar la definición: ${lista(superan.map(x => hhmm(x.hora)))} queda fuera y supera a alguna hora incluida.` : ''};
}
const porVolumen = d => [...d.zonas].sort((x, y) => y.incidentes - x.incidentes);
const nodosPorZona = d => d.zonas.filter(z => z.nodos).sort((x, y) => y.nodos - x.nodos);
const nombres = zs => lista(zs.map(z => t(z.zona)));

// Fuerza de la diferencia frente al margen de error (calculada en el backend).
const etiquetaSenal = z => z.senal === 'clara' ? 'señal clara' : z.senal;
const notaSenal = d => d.zonas.some(z => z.senal === 'indicio')
  ? `«Indicio»: supera su margen, pero no resiste la corrección por comparar ${d.zonas.length} municipios a la vez.` : '';

// Marcas directas sobre las barras: margen de error, referencia general y etiqueta del máximo.
const marcas = {
  id: 'marcas',
  afterDatasetsDraw(chart, _, o) {
    const {ctx, chartArea: a, scales: {x, y}} = chart;
    const barras = chart.getDatasetMeta(0).data;
    ctx.save();
    ctx.strokeStyle = ctx.fillStyle = '#1a202c';
    ctx.lineWidth = 1;
    o.margenes?.forEach((m, i) => {
      const v = chart.data.datasets[0].data[i], fila = barras[i].y;
      const [izq, der] = [x.getPixelForValue(v - m), x.getPixelForValue(v + m)];
      ctx.beginPath();
      ctx.moveTo(izq, fila); ctx.lineTo(der, fila);
      ctx.moveTo(izq, fila - 5); ctx.lineTo(izq, fila + 5);
      ctx.moveTo(der, fila - 5); ctx.lineTo(der, fila + 5);
      ctx.stroke();
    });
    if (o.referencia !== undefined) {
      const px = x.getPixelForValue(o.referencia);
      ctx.setLineDash([4, 3]);
      ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke();
      ctx.setLineDash([]);
      ctx.font = '11px sans-serif'; ctx.textAlign = 'center';
      ctx.fillText(o.texto, px, a.top - 4);
    }
    if (o.maximo !== undefined) {
      const v = chart.data.datasets[0].data[o.maximo];
      ctx.font = 'bold 11px sans-serif'; ctx.textAlign = 'center'; ctx.fillStyle = FOCO;
      ctx.fillText(miles(v), barras[o.maximo].x, y.getPixelForValue(v) - 4);
    }
    ctx.restore();
  },
};

// ── SEGUIMIENTO ─────────────────────────────────────────────────────────
function pintarSeguimiento(d) {
  const k = d.kpis;
  $('subtitulo').textContent = `${miles(k.total)} incidentes · ${d.zonas.length} municipios`;
  $('periodo').textContent = `Periodo registrado: ${periodo(k)}`;

  const tarjetas = [
    ['Total incidentes', miles(k.total), '', `${n1(k.total / k.dias)} por día en promedio`],
    ['Retraso promedio', n1(k.retraso_promedio), 'min', `media de ${miles(k.total)} reportes`],
    [`Retraso P${P.percentil}`, Math.round(k.retraso_p90), 'min', `el ${100 - P.percentil}% de los reportes lo alcanza o supera`, 'kpi-crit'],
    ['En hora pico', Math.round(k.pct_hora_pico), '%', `Horas ${tramos(P.horas_pico)} (${P.horas_pico.length} de 24)`],
    ['Retraso total', miles(Math.round(k.retraso_total_h)), 'h', 'Suma de los retrasos del periodo'],
  ];
  $('kpis').innerHTML = tarjetas.map(([etiqueta, valor, unidad, sub, clase = '']) => `
    <div class="kpi ${clase}">
      <div class="kpi-label">${etiqueta}</div>
      <div class="kpi-value">${valor} <span style="font-size:.95rem;font-weight:400">${unidad}</span></div>
      <div class="kpi-sub">${sub}</div>
    </div>`).join('');

  const volumen = porVolumen(d)[0];
  const lento = mayorDe(d.tipos, x => x.retraso_prom);
  const pesado = mayorDe(d.tipos, x => x.horas_total);
  const carga = horaPico(d);
  $('titular').textContent = `${nombre(volumen.zona)} reúne el ${Math.round(100 * volumen.incidentes / k.total)}% de los reportes. ` +
    (lento === pesado ? `El tipo «${nombre(lento.tipo_incidente).toLowerCase()}» es el que más retrasa por reporte y el que más horas acumula. `
      : `Por reporte, el tipo que más retrasa es «${nombre(lento.tipo_incidente).toLowerCase()}»; en horas acumuladas, «${nombre(pesado.tipo_incidente).toLowerCase()}». `) +
    `La hora pico (${franjas(carga.horas)}) reúne el ${Math.round(carga.pct)}% de los reportes.`;

  pintarZonas(d);
  pintarTipos(d);
  pintarGrupos(d);
  pintarHoras(d, carga);
  pintarDispersion(d);
  pintarHeatmap(d);
  pintarSeveridad(d);
  pintarClima(d);
  pintarCalidad(d);
}

function pintarZonas(d) {
  const zonas = [...d.zonas].sort((x, y) => y.retraso_prom - x.retraso_prom);
  const general = d.kpis.retraso_promedio;
  grafica('chartZona', {
    type: 'bar',
    data: {labels: zonas.map(z => nombre(z.zona)), datasets: [{label: 'Retraso promedio (min)', data: zonas.map(z => z.retraso_prom),
      backgroundColor: zonas.map((_, i) => i ? CONTEXTO : FOCO)}]},
    options: {indexAxis: 'y', layout: {padding: {top: 14}},
      plugins: {legend: {display: false}, tooltip: {callbacks: {label: c => `${n1(c.raw)} ± ${n1(zonas[c.dataIndex].margen)} min`}},
        marcas: {margenes: zonas.map(z => z.margen), referencia: general, texto: `general ${n1(general)}`}},
      scales: {x: {beginAtZero: true, suggestedMax: Math.max(...zonas.map(z => z.retraso_prom + z.margen)), title: {display: true, text: 'Minutos de retraso promedio'}},
        y: {grid: {display: false}}}},
    plugins: [marcas],
  });
  const [primera, ultima] = [zonas[0], zonas.at(-1)];
  const fuera = zonas.filter(z => z.senal).map(z => `${t(z.zona)} ${signo(z.delta)} min (${etiquetaSenal(z)})`);
  $('lecZona').innerHTML = `Entre ${t(primera.zona)} y ${t(ultima.zona)} hay ${n1(primera.retraso_prom - ultima.retraso_prom)} min. ` +
    (fuera.length ? `Se apartan del promedio general más que su margen: ${fuera.join(', ')}. ${notaSenal(d)}` : 'Ningún municipio se aparta del promedio general más que su margen.');
}

function pintarTipos(d) {
  const tipos = [...d.tipos].sort((x, y) => y.retraso_prom - x.retraso_prom);
  const panel = (id, valores, colores, formato) => grafica(id, {
    type: 'bar',
    data: {labels: tipos.map(x => nombre(x.tipo_incidente)), datasets: [{data: valores, backgroundColor: colores}]},
    options: {indexAxis: 'y', plugins: {legend: {display: false}, tooltip: {callbacks: {label: c => formato(c.raw)}}},
      scales: {x: {beginAtZero: true}, y: {grid: {display: false}, ticks: {autoSkip: false, font: {size: 11}}}}},
  });
  panel('chartTipoRetraso', tipos.map(x => x.retraso_prom), tipos.map((_, i) => i ? CONTEXTO : FOCO), v => `${n1(v)} min`);
  panel('chartTipoVolumen', tipos.map(x => x.incidentes), CONTEXTO, v => `${miles(v)} reportes`);

  const lento = tipos[0], pesado = mayorDe(tipos, x => x.horas_total);
  const total = suma(tipos, x => x.horas_total);
  const ficha = x => `«${t(x.tipo_incidente).toLowerCase()}», ${n1(x.retraso_prom)} min por reporte en ${miles(x.incidentes)} reportes (${Math.round(100 * x.horas_total / total)}% de las horas de retraso)`;
  $('lecTipo').innerHTML = lento === pesado ? `El tipo que más retrasa y más horas acumula: ${ficha(lento)}.`
    : `Mayor retraso por reporte: ${ficha(lento)}. Más horas acumuladas: ${ficha(pesado)}. El impacto por evento y el impacto total piden prioridades distintas.`;
}

function pintarGrupos(d) {
  const total = d.kpis.total;
  tabla('grupoTable', ['Grupo', 'Tipos que incluye', 'Reportes', '% del total', 'Retraso prom.', 'Horas de retraso'], d.grupos.map(g => [
    b(esc(g.grupo)), g.tipos.split('|').map(t).join(', '), miles(g.incidentes), `${n1(100 * g.incidentes / total)}%`,
    `${n1(g.retraso_prom)} ± ${n1(g.margen)} min`, miles(Math.round(g.horas_total)),
  ]));
  if (d.grupos.length < 2) {
    $('lecGrupo').textContent = 'Los reportes pertenecen a un solo grupo.';
    return;
  }
  const [mas, menos] = [...d.grupos].sort((x, y) => y.retraso_prom - x.retraso_prom);
  const lento = mayorDe(d.tipos, x => x.retraso_prom);
  const suGrupo = d.grupos.find(g => g.tipos.split('|').includes(lento.tipo_incidente));
  $('lecGrupo').textContent = `El grupo ${mas.grupo.toLowerCase()} promedia ${n1(mas.retraso_prom - menos.retraso_prom)} min más que el ${menos.grupo.toLowerCase()}. ` +
    `La agrupación viene del informe original y no es homogénea: el tipo con más retraso por reporte, «${nombre(lento.tipo_incidente).toLowerCase()}», es del grupo ${suGrupo.grupo.toLowerCase()}.`;
}

function pintarHoras(d, carga) {
  const altas = new Set(carga.horas);
  $('notaHora').textContent = 'en rojo: hora pico';
  grafica('chartHora', {
    type: 'bar',
    data: {labels: d.horas.map(x => hhmm(x.hora)), datasets: [{label: 'Reportes', data: d.horas.map(x => x.incidentes),
      backgroundColor: d.horas.map(x => altas.has(x.hora) ? FOCO : CONTEXTO)}]},
    options: {layout: {padding: {top: 12}}, plugins: {legend: {display: false}, marcas: {maximo: d.horas.indexOf(carga.maxima)}},
      scales: {y: {beginAtZero: true, grace: '8%', title: {display: true, text: 'Reportes'}}, x: {grid: {display: false}}}},
    plugins: [marcas],
  });
  $('lecHora').textContent = `La hora pico (${franjas(carga.horas)}) reúne el ${Math.round(carga.pct)}% de los reportes en ${carga.horas.length} de 24 horas. ` +
    `El máximo es a las ${hhmm(carga.maxima.hora)} (${miles(carga.maxima.incidentes)}).${carga.aviso}`;
}

function pintarDispersion(d) {
  // Desplazamiento horizontal fijo por reporte: separa puntos sin que se muevan al refrescar.
  const desvio = id => ((id * 0.618034) % 1 - .5) * .75;
  const series = P.severidades.map(s => ({s, filas: d.incidentes.filter(i => i.severidad === s)}));
  grafica('chartDispersion', {
    data: {datasets: [
      {type: 'line', label: 'Mediana por hora', data: d.horas.map(h => ({x: h.hora, y: h.retraso_mediana})), borderColor: FOCO, backgroundColor: FOCO, borderWidth: 2, pointRadius: 2},
      ...series.map(({s, filas}) => ({type: 'scatter', label: nombre(s), pointRadius: 1.6, borderWidth: 0, backgroundColor: colorSev(s) + 'b0',
        data: filas.map(i => ({x: i.hora + desvio(i.id_reporte), y: i.retraso_min}))})),
    ]},
    options: {animation: false, events: [], plugins: {legend: {labels: {usePointStyle: true, boxWidth: 8}}},
      scales: {x: {type: 'linear', min: -.5, max: 23.5, ticks: {stepSize: .5, autoSkip: false, maxRotation: 0, callback: v => v >= 0 && v % 3 === 0 ? hhmm(v) : null}, grid: {display: false}},
        y: {beginAtZero: true, title: {display: true, text: 'Retraso (min)'}}}},
  });
  const porSev = series.filter(x => x.filas.length).map(x => `${nombre(x.s).toLowerCase()} ${Math.round(mediana(x.filas.map(i => i.retraso_min)))}`);
  const medianas = d.horas.map(h => h.retraso_mediana);
  $('lecDispersion').textContent = `La mediana por hora va de ${Math.round(Math.min(...medianas))} a ${Math.round(Math.max(...medianas))} min. ` +
    `Mediana en minutos por severidad: ${porSev.join(', ')}. Las nubes se traslapan: la severidad no determina por sí sola el retraso.`;
}

function pintarHeatmap(d) {
  const horas = rangoHoras(d);
  const celdas = {};
  d.zona_hora.forEach(x => celdas[`${x.zona}|${x.hora}`] = x.incidentes);
  const maximo = Math.max(...d.zona_hora.map(x => x.incidentes));
  const zonas = porVolumen(d).map(z => z.zona);
  $('heatmapTable').innerHTML = `<thead><tr><th>Municipio</th>${horas.map(h => `<th>${h}h</th>`).join('')}</tr></thead><tbody>` +
    zonas.map(z => `<tr><td class="zona-label">${t(z)}</td>` + horas.map(h => {
      const v = celdas[`${z}|${h}`] || 0, p = v / maximo;
      const fondo = `rgb(${Math.round(245 - p * 214)},${Math.round(247 - p * 169)},${Math.round(250 - p * 129)})`;
      return `<td style="background:${fondo};color:${p >= .5 ? '#fff' : '#1a202c'}${v === maximo ? ';outline:2px solid ' + FOCO : ''}">${v}</td>`;
    }).join('') + '</tr>').join('') + '</tbody>';
  const picos = zonas.map(z => mayorDe(d.zona_hora.filter(x => x.zona === z), x => x.incidentes));
  $('lecHeatmap').innerHTML = `Hora con más reportes: ${picos.map(p => `${t(p.zona)} ${hhmm(p.hora)} (${p.incidentes})`).join(' · ')}. ` +
    'La escala es común, así que los municipios con pocos reportes se ven pálidos.';
}

function pintarSeveridad(d) {
  const sev = {};
  d.severidad_zona.forEach(x => sev[`${x.zona}|${x.severidad}`] = x.incidentes);
  const parte = (z, s) => 100 * (sev[`${z.zona}|${s}`] || 0) / z.incidentes;
  const tope = P.severidades.at(-1);
  const zonas = [...d.zonas].sort((x, y) => parte(y, tope) - parte(x, tope));
  const orden = [...P.severidades].reverse();
  grafica('chartSeveridad', {
    type: 'bar',
    data: {labels: zonas.map(z => nombre(z.zona)), datasets: orden.map(s => ({label: nombre(s), backgroundColor: colorSev(s), data: zonas.map(z => parte(z, s))}))},
    options: {indexAxis: 'y',
      plugins: {tooltip: {callbacks: {label: c => `${c.dataset.label}: ${n1(c.raw)}% (${miles(sev[`${zonas[c.dataIndex].zona}|${orden[c.datasetIndex]}`] || 0)})`}}},
      scales: {x: {stacked: true, max: 100, ticks: {callback: v => v + '%'}}, y: {stacked: true, grid: {display: false}}}},
  });
  const [alta, baja] = [zonas[0], zonas.at(-1)];
  $('lecSeveridad').textContent = `La proporción de severidad ${nombre(tope).toLowerCase()} va del ${Math.round(parte(baja, tope))}% (${nombre(baja.zona)}) ` +
    `al ${Math.round(parte(alta, tope))}% (${nombre(alta.zona)}): ${n1(parte(alta, tope) - parte(baja, tope))} puntos entre los extremos. Las barras al 100% comparan la mezcla, no el volumen.`;
}

function pintarClima(d) {
  const pct = v => `${n1(v * 100)}%`;
  const min = v => v === null ? '—' : `${n1(v)} min`;
  $('notaFalla').textContent = `falla = ${lista(P.tipos_infraestructura.map(v => nombre(v).toLowerCase()))}`;
  const lento = mayorDe(d.clima, c => c.retraso_prom);
  tabla('climaTable', ['Clima', 'Reportes', 'Fallas de infra&shy;estructura', 'Inunda&shy;ciones', 'Retraso prom.', 'Sin inunda&shy;ciones'], d.clima.map(c => [
    t(c.clima), miles(c.incidentes), pct(c.tasa_falla), pct(c.tasa_inundacion),
    c === lento ? `<span class="badge badge-crit">${min(c.retraso_prom)}</span>` : min(c.retraso_prom),
    min(c.retraso_sin_inundacion),
  ]));
  const otros = d.clima.filter(c => c !== lento);
  const resto = otros.length ? suma(otros, c => c.retraso_prom * c.incidentes) / suma(otros, c => c.incidentes) : null;
  $('lecClima').textContent = (resto === null ? '' : `Clima «${nombre(lento.clima).toLowerCase()}»: retraso promedio de ${n1(lento.retraso_prom)} min contra ${n1(resto)} en el resto; sin contar inundaciones, ${min(lento.retraso_sin_inundacion)}. `) +
    'Los porcentajes son la mezcla de tipos dentro de cada clima. Es una asociación del periodo, sin control de exposición: no implica causalidad.';
}

function pintarCalidad(d) {
  const {recibidos, reglas} = d.calidad;
  $('resumenCalidad').textContent = `${miles(recibidos)} reportes recibidos · ${miles(d.kpis.total)} válidos · ${miles(recibidos - d.kpis.total)} descartados`;
  tabla('calidadTable', ['Regla de limpieza', 'Acción', 'Reportes'], reglas.map(r => [
    esc(r.regla),
    `<span class="badge ${r.accion === 'descartado' ? 'badge-crit' : 'badge-std'}">${esc(r.accion)}</span>`,
    miles(r.registros),
  ]));
  const descartes = reglas.filter(r => r.accion === 'descartado');
  const principal = descartes.length ? mayorDe(descartes, r => r.registros) : null;
  $('lecCalidad').textContent = `Se descarta el ${n1(100 * (recibidos - d.kpis.total) / recibidos)}% de lo recibido` +
    (principal?.registros ? `; la regla que más descarta es «${principal.regla.toLowerCase()}» (${miles(principal.registros)}).` : '.');
}

// ── RECOMENDACIONES ─────────────────────────────────────────────────────
function hallazgoNodos(d) {
  const con = nodosPorZona(d), total = d.nodos.length;
  if (!total) return 'No hay cruces críticos de semáforo';
  const lideres = con.filter(z => z.nodos === con[0].nodos);
  const cruces = plural(total, 'cruce crítico', 'cruces críticos');
  if (lideres.length > 1) return `Hay ${cruces} de semáforo; ${lista(lideres.map(z => nombre(z.zona)))} empatan con ${lideres[0].nodos}`;
  const [z] = lideres;
  if (z.nodos > total / 2) return `${nombre(z.zona)} concentra ${z.nodos} de ${cruces} de semáforo`;
  return `${nombre(z.zona)} es el municipio con más cruces críticos de semáforo (${z.nodos} de ${total}), sin reunir la mayoría`;
}

function pintarRecomendacion(d) {
  const k = d.kpis;
  const maxIc = d.zonas[0].ic;
  const prioritarias = d.zonas.filter(z => z.prioritaria);
  const verboIc = prioritarias.length > 1 ? 'encabezan' : 'encabeza';
  const empates = d.zonas.slice(1).map((z, i) => [d.zonas[i], z]).filter(([x, y]) => x.ic - y.ic < P.ic_empate);
  const notaEmpate = empates.map(([x, y]) => `${nombre(x.zona)} y ${nombre(y.zona)} (${x.ic.toFixed(3)} y ${y.ic.toFixed(3)})`).join('; ');

  $('insight').textContent = `${hallazgoNodos(d)}. ${lista(prioritarias.map(z => nombre(z.zona)))} ${verboIc} el Índice de Criticidad` +
    (empates.some(([x]) => x === d.zonas[0]) ? ', prácticamente empatados en el primer lugar.' : '.');
  $('formulaIc').textContent = `Índice de Criticidad = ${P.peso_retraso} × retraso reescalado + ${P.peso_volumen} × volumen reescalado`;
  $('notaIc').textContent = 'Cada componente se reescala entre municipios: 0 para el menor valor y 1 para el mayor. La priorización semafórica usa un filtro por cruce, independiente del índice. La población solo da contexto y no entra al índice. Las cifras no implican causalidad.';

  tabla('icTable', ['#', 'Municipio', 'Índice de criticidad', 'Aporte retraso', 'Aporte volumen', 'Retraso prom.', 'Reportes', 'Por 100 mil hab.', 'Δ vs promedio', 'Estado'], d.zonas.map((z, i) => [
    i + 1,
    `<span class="badge badge-zona">${t(z.zona)}</span>`,
    `<div class="ic-bar-wrap"><div class="ic-bar" style="width:${Math.round(70 * z.ic / maxIc)}px;background:${z.prioritaria ? FOCO : CONTEXTO}"></div><span class="ic-val">${z.ic.toFixed(3)}</span></div>`,
    z.aporte_retraso.toFixed(3), z.aporte_volumen.toFixed(3),
    `${n1(z.retraso_prom)} min`, miles(z.incidentes), n1(z.tasa_100k), `${signo(z.delta)} ± ${n1(z.margen)} min${z.senal ? ` (${etiquetaSenal(z)})` : ''}`,
    z.prioritaria ? '<span class="badge badge-crit">Prioritaria</span>' : '<span class="badge badge-std">Estándar</span>',
  ]));

  const amplitud = f => Math.max(...d.zonas.map(f)) - Math.min(...d.zonas.map(f));
  const [tasaMax, tasaMin] = [mayorDe(d.zonas, z => z.tasa_100k), menorDe(d.zonas, z => z.tasa_100k)];
  const ultimo = d.zonas.at(-1);
  $('lecturaIc').innerHTML = `${lista(prioritarias.map(z => b(`${t(z.zona)} (${z.ic.toFixed(3)})`)))} ${verboIc} el ranking. ` +
    (notaEmpate ? `Prácticamente empatados: ${b(esc(notaEmpate))}. ` : '') +
    `El índice es relativo: ${n1(amplitud(z => z.retraso_prom))} min separan al menor y al mayor retraso promedio y recorren todo su peso, ` +
    `igual que ${miles(amplitud(z => z.incidentes))} reportes en volumen. Un valor bajo, como el de ${t(ultimo.zona)} (${ultimo.ic.toFixed(3)}), significa estar cerca del menor, no estar sin problemas. ` +
    `Por habitante, ${t(tasaMax.zona)} registra ${n1(tasaMax.tasa_100k)} reportes por 100 mil y ${t(tasaMin.zona)}, ${n1(tasaMin.tasa_100k)}.`;

  const media = k.media_por_zona;
  const ambas = d.zonas.filter(z => z.es_critica);
  const soloRetraso = d.zonas.filter(z => z.delta > 0 && z.incidentes <= media);
  const soloVolumen = d.zonas.filter(z => z.delta <= 0 && z.incidentes > media);
  $('lecturaBandera').innerHTML = `Condición: retraso por encima del promedio general (${n1(k.retraso_promedio)} min) ${b('y')} volumen mayor al promedio por municipio (${miles(Math.round(media))} reportes). ` +
    (ambas.length ? `La cumplen: ${b(nombres(ambas))}. ` : 'Ningún municipio cumple ambas. ') +
    (soloRetraso.length ? `Solo la de retraso: ${nombres(soloRetraso)}. ` : '') +
    (soloVolumen.length ? `Solo la de volumen: ${nombres(soloVolumen)}.` : '');

  $('tarjetasZona').innerHTML = d.zonas.map((z, i) => `
    <article class="zona-card" style="border-top-color:${z.prioritaria ? FOCO : CONTEXTO}">
      <h3>${i + 1}. ${t(z.zona)}</h3>
      <div class="zona-ic">${z.ic.toFixed(3)} <span>índice</span></div>
      <dl>
        <dt>Retraso promedio</dt><dd>${n1(z.retraso_prom)} min</dd>
        <dt>Reportes</dt><dd>${miles(z.incidentes)}</dd>
        <dt>Por 100 mil hab.</dt><dd>${n1(z.tasa_100k)}</dd>
        <dt>Cruces críticos</dt><dd>${z.nodos}</dd>
      </dl>
    </article>`).join('');

  pintarTendencia(d);

  $('filtroNodos').textContent = `al menos ${P.min_eventos_nodo} fallas de ${lista(P.tipos_semaforo.map(v => nombre(v).toLowerCase()))} con retraso ≥ P${P.percentil} de ese tipo (${n1(k.p90_semaforo)} min)`;
  tabla('nodosTable', ['Municipio', 'Cruce', 'Fallas graves', 'Retraso prom.', 'Retraso máx.', 'Última falla', 'Coordenadas'], d.nodos.map(n => [
    `<span class="badge badge-zona">${t(n.zona)}</span>`, esc(n.cruce),
    `<strong>${n.eventos}</strong>`, `${n1(n.retraso_prom)} min`, `${n.retraso_max} min`,
    esc(n.ultima_fecha), `${n.latitud.toFixed(5)}, ${n.longitud.toFixed(5)}`,
  ]));
  const cubiertas = suma(d.nodos, n => n.eventos);
  $('lecturaNodos').innerHTML = `${b(esc(hallazgoNodos(d)))}. La tabla es un subconjunto: reúne ${miles(cubiertas)} de las ${miles(k.fallas_graves)} fallas graves (de ${miles(k.fallas_semaforo)} fallas de semáforo) y no representa todos los puntos con fallas de la ciudad. Con pocos eventos por cruce, conviene confirmarlo en campo.`;

  pintarAcciones(d, cubiertas);
}

function pintarTendencia(d) {
  const semanas = [...new Set(d.semanas.map(s => s.semana))].sort();
  const corta = s => fecha(s, {day: 'numeric', month: 'short'});
  $('notaTendencia').textContent = `${plural(semanas.length, 'semana completa', 'semanas completas')} · fecha de inicio · punteado: general`;
  if (!semanas.length) {
    $('tendencia').innerHTML = '';
    $('lecTendencia').textContent = 'Se necesita al menos una semana completa de datos.';
    return;
  }
  const tope = Math.ceil(Math.max(...d.semanas.map(s => s.retraso_prom)) / 20) * 20;
  const general = Object.fromEntries(d.semanas.map(s => [s.semana, s.retraso_general]));
  $('tendencia').innerHTML = d.zonas.map((z, i) => `<div><div class="panel-titulo">${t(z.zona)}</div><div class="mini"><canvas id="semana${i}"></canvas></div></div>`).join('');
  d.zonas.forEach((z, i) => {
    const propias = Object.fromEntries(d.semanas.filter(s => s.zona === z.zona).map(s => [s.semana, s.retraso_prom]));
    const color = z.racha >= P.semanas_revision ? FOCO : SECUNDARIO;
    grafica('semana' + i, {
      type: 'line',
      data: {labels: semanas.map(corta), datasets: [
        {label: nombre(z.zona), data: semanas.map(s => propias[s] ?? null), borderColor: color, backgroundColor: color, borderWidth: 2, pointRadius: 2},
        {label: 'General', data: semanas.map(s => general[s] ?? null), borderColor: NEUTRO, backgroundColor: NEUTRO, borderDash: [4, 3], borderWidth: 1, pointRadius: 0},
      ]},
      options: {plugins: {legend: {display: false}, tooltip: {mode: 'index', intersect: false, callbacks: {label: c => `${c.dataset.label}: ${n1(c.raw)} min`}}},
        scales: {y: {min: 0, max: tope, ticks: {maxTicksLimit: 5}}, x: {grid: {display: false}, ticks: {maxTicksLimit: 4, maxRotation: 0, font: {size: 10}}}}},
    });
  });
  const enRevision = d.zonas.filter(z => z.racha >= P.semanas_revision);
  const larga = mayorDe(d.zonas, z => z.racha);
  $('lecTendencia').innerHTML = `Regla: revisión técnica si el delta contra el general crece ${P.semanas_revision} semanas seguidas. ` +
    (enRevision.length ? `La cumplen: ${b(nombres(enRevision))}.`
      : larga.racha ? `Ningún municipio la cumple; la racha vigente más larga es de ${plural(larga.racha, 'semana', 'semanas')} (${t(larga.zona)}).`
        : 'Ningún municipio la cumple: en la última semana el delta no creció en ninguno.') +
    ' Los municipios con pocos reportes oscilan más.';
}

function pintarAcciones(d, cubiertas) {
  const k = d.kpis, carga = horaPico(d);
  const reparto = lista(nodosPorZona(d).map(z => `${z.nodos} en ${t(z.zona)}`));
  const arriba = d.zonas.filter(z => z.senal && z.delta > 0).sort((x, y) => y.delta - x.delta);
  const enRevision = d.zonas.filter(z => z.racha >= P.semanas_revision);
  const acciones = [];
  if (d.nodos.length) {
    const [primero] = d.nodos;
    acciones.push([
      `Auditoría y mantenimiento en ${plural(d.nodos.length, 'cruce crítico', 'cruces críticos')}`,
      `Revisar el estado de los equipos en las intersecciones identificadas (${reparto}) y definir una respuesta rápida ante fallas recurrentes. Evaluar sincronización solo donde la auditoría muestre cruces de un mismo corredor.`,
      `${miles(cubiertas)} de ${miles(k.fallas_graves)} fallas graves ocurren en estos cruces · empezar por ${esc(primero.cruce)} (${t(primero.zona)}): ${primero.eventos} fallas, ${n1(primero.retraso_prom)} min en promedio`,
    ]);
  }
  acciones.push([
    `Refuerzo operativo en hora pico: ${franjas(carga.horas)}`,
    `Reasignar cuadrillas y agentes viales a estas franjas. Es una acción operativa, sin obra física.${carga.aviso}`,
    `${Math.round(carga.pct)}% de los reportes en ${carga.horas.length} de 24 horas · máximo a las ${hhmm(carga.maxima.hora)} (${miles(carga.maxima.incidentes)})`,
  ]);
  acciones.push([
    enRevision.length ? `Revisión técnica del retraso en ${nombres(enRevision)}`
      : arriba.length ? `Seguimiento semanal prioritario de ${nombres(arriba)}` : 'Seguimiento semanal del retraso',
    `Revisar cada semana el delta de retraso por municipio; si crece ${P.semanas_revision} semanas seguidas, iniciar revisión técnica.`,
    (arriba.length ? `Por encima del general: ${arriba.map(z => `${t(z.zona)} ${signo(z.delta)} ± ${n1(z.margen)} min (${etiquetaSenal(z)})`).join(', ')}` : 'Ningún municipio supera el general más que su margen') +
      ` · en racha de revisión: ${enRevision.length ? nombres(enRevision) : 'ninguno'}`,
  ]);
  $('acciones').innerHTML = acciones.map(([titulo, cuerpo, evidencia], i) => `
    <li class="proposal-item"><div class="proposal-num">${i + 1}</div><div>
      <div class="proposal-title">${titulo}</div><div class="proposal-body">${cuerpo}</div>
      <div class="proposal-evidence">Evidencia: ${evidencia}</div></div></li>`).join('');
}

// ── MAPAS ───────────────────────────────────────────────────────────────
function crearMapa(id) {
  const mapa = L.map(id, {preferCanvas: true, zoomSnap: .25});
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {attribution: '© OpenStreetMap', maxZoom: 18}).addTo(mapa);
  return mapa;
}
let mapaIncidentes, mapaIc, mapaRegistro, capaIncidentes, capaIc, marcador, limites;
const porEncuadrar = new Map();                   // mapa -> puntos que debe mostrar
const encuadrados = new Set();

// Leaflet solo puede encuadrar un contenedor visible; se hace una sola vez por mapa.
function ajustarMapas() {
  [mapaIncidentes, mapaIc, mapaRegistro].forEach(mapa => {
    if (!mapa?.getContainer().offsetWidth) return;
    mapa.invalidateSize();
    if (!encuadrados.has(mapa) && porEncuadrar.has(mapa)) {
      mapa.fitBounds(porEncuadrar.get(mapa));
      encuadrados.add(mapa);
    }
  });
}

const RADIO_MAX = 6.5;
// El área del círculo es proporcional al retraso (radio ∝ raíz).
const radio = retraso => Math.max(.8, RADIO_MAX * Math.sqrt(retraso / P.limites.retraso_min[1]));
const marcarNodos = (d, capa) => d.nodos.forEach(n => L.marker([n.latitud, n.longitud], {icon: L.divIcon({className: 'nodo-cuadro', iconSize: [13, 13]})})
  .bindPopup(`${t(n.zona)}<br>${esc(n.cruce)}<br>${n.eventos} fallas graves · ${n1(n.retraso_prom)} min en promedio`)
  .bindTooltip(esc(n.cruce)).addTo(capa));

function pintarMapa(d) {
  capaIncidentes.clearLayers();
  const detalle = i => `#${i.id_reporte} · ${t(i.zona)}<br>${esc(i.cruce)}<br>${t(i.tipo_incidente)} · ${t(i.severidad)}<br>${i.retraso_min} min · ${hhmm(i.hora)}`;
  // En orden de captura: ordenar por severidad dejaría un tono encima y exageraría su presencia.
  d.incidentes.forEach(i => L.circleMarker([i.latitud, i.longitud], {radius: radio(i.retraso_min), stroke: false, fillColor: colorSev(i.severidad), fillOpacity: .6})
    .bindPopup(detalle(i)).addTo(capaIncidentes));
  marcarNodos(d, capaIncidentes);

  const max = P.limites.retraso_min[1];
  $('leyendaMapa').innerHTML = P.severidades.map(s => `<div class="map-legend-item"><div class="legend-dot" style="background:${colorSev(s)}"></div>${t(s)}</div>`).join('') +
    [max / 8, max / 2, max].map(v => `<div class="map-legend-item"><div class="legend-ring" style="width:${2 * radio(v)}px;height:${2 * radio(v)}px"></div>${v} min</div>`).join('') +
    `<div class="map-legend-item"><div class="nodo-cuadro"></div>Cruce crítico de semáforo (${d.nodos.length})</div>`;
  $('lecMapa').textContent = `Los cuadros marcan ${plural(d.nodos.length, 'cruce', 'cruces')} con fallas de semáforo graves y repetidas. Son un subconjunto de las fallas con más retraso, no todos los puntos con problemas.`;

  const puntos = d.incidentes.map(i => [i.latitud, i.longitud]);
  porEncuadrar.set(mapaIncidentes, puntos);
  porEncuadrar.set(mapaRegistro, puntos);
}

// Coropleta: escala secuencial de un solo tono, lineal entre 0 y 1.
const tonoIc = v => `rgb(${Math.round(247 - v * 239)},${Math.round(251 - v * 203)},${Math.round(255 - v * 148)})`;

function pintarCoropleta(d) {
  capaIc.clearLayers();
  const porNombre = Object.fromEntries(d.zonas.map(z => [z.zona, z]));
  const poligonos = L.geoJSON(limites, {
    style: f => ({color: NEUTRO, weight: 1.5, fillColor: tonoIc(porNombre[f.properties.zona]?.ic ?? 0), fillOpacity: .85}),
    onEachFeature: (f, capa) => {
      const z = porNombre[f.properties.zona];
      capa.bindTooltip(z ? `${t(z.zona)}<br><strong>${z.ic.toFixed(3)}</strong>` : t(f.properties.zona), {permanent: true, direction: 'center', className: 'etiqueta-mapa'});
    },
  }).addTo(capaIc);
  marcarNodos(d, capaIc);
  porEncuadrar.set(mapaIc, poligonos.getBounds());
  $('leyendaIc').innerHTML = `<div class="map-legend-item">Índice 0 <div class="legend-escala" style="background:linear-gradient(90deg,${tonoIc(0)},${tonoIc(.5)},${tonoIc(1)})"></div> 1</div>` +
    '<div class="map-legend-item"><div class="nodo-cuadro"></div>Cruce crítico de semáforo</div>';
  const alto = d.zonas[0];
  const conNodos = nodosPorZona(d);
  $('lecMapaIc').textContent = `El tono más intenso corresponde a ${nombre(alto.zona)} (${alto.ic.toFixed(3)}).` +
    (conNodos.length && conNodos[0].nodos > alto.nodos ? ` Los cruces críticos señalan otra prioridad: ${nombre(conNodos[0].zona)} tiene más (${conNodos[0].nodos} contra ${alto.nodos}).` : '') +
    ' Cada polígono es el municipio completo, incluidas áreas sin reportes.';
}

// ── REGISTRO ────────────────────────────────────────────────────────────
async function cargarRecientes() {
  const filas = await api('/api/incidentes?limit=10');
  tabla('recientesTable', ['ID', 'Fecha', 'Hora', 'Municipio', 'Cruce', 'Tipo', 'Severidad', 'Retraso', 'Estado'], filas.map(i => [
    i.id_reporte, esc(i.fecha), hhmm(i.hora), t(i.zona), esc(i.cruce), t(i.tipo_incidente), t(i.severidad), `${i.retraso_min} min`, t(i.estado),
  ]));
}

// Límites de captura según las reglas de limpieza.
function aplicarLimites() {
  const campos = $('formulario').elements;
  Object.entries(P.limites).forEach(([campo, [min, max]]) => Object.assign(campos[campo], {min, max}));
  campos.cruce.maxLength = P.cruce_max;
}

async function prepararFormulario() {
  const form = $('formulario');
  const {cruce, ...catalogos} = await api('/api/catalogos');
  $('listaCruces').innerHTML = cruce.map(v => `<option value="${esc(v)}"></option>`).join('');
  Object.entries(catalogos).forEach(([campo, valores]) => {
    form.elements[campo].innerHTML = '<option value="">Selecciona…</option>' +
      valores.map(v => `<option value="${esc(v)}">${t(v)}</option>`).join('');
  });

  mapaRegistro.on('click', e => {
    form.elements.latitud.value = e.latlng.lat.toFixed(6);
    form.elements.longitud.value = e.latlng.lng.toFixed(6);
    marcador?.remove();
    marcador = L.circleMarker(e.latlng, {radius: 8, color: '#5c1111', fillColor: FOCO, fillOpacity: .9}).addTo(mapaRegistro);
  });

  form.addEventListener('submit', async evento => {
    evento.preventDefault();
    const boton = form.querySelector('button'), mensaje = $('mensajeForm');
    const datos = Object.fromEntries(new FormData(form));
    ['retraso_min', 'latitud', 'longitud'].forEach(c => datos[c] = Number(datos[c]));
    boton.disabled = true;
    try {
      const r = await api('/api/incidentes', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(datos)});
      mensaje.className = 'callout callout-green';
      mensaje.textContent = `Incidente #${r.id_reporte} guardado. La base tiene ahora ${miles(r.total)} incidentes válidos.`;
      form.reset();
      marcador?.remove();
      await ciclo();
    } catch (error) {
      mensaje.className = 'callout callout-red';
      mensaje.textContent = `No se pudo completar: ${error.message}`;
    } finally {
      boton.disabled = false;
    }
  });
}

// ── ACTUALIZACIÓN AUTOMÁTICA ────────────────────────────────────────────
let huella, formularioListo = false, ultimaPeticion = 0, temporizador;

// Consulta la base y repinta solo si algo cambió, para no mover mapas ni cerrar ventanas.
async function refrescar() {
  const turno = ++ultimaPeticion;
  limites ??= await api('/api/municipios');
  const datos = await api('/api/dashboard');
  if (turno !== ultimaPeticion) return;           // hay una consulta más reciente en curso
  const nueva = JSON.stringify(datos);
  if (nueva !== huella) {
    P = datos.parametros;
    pintarSeguimiento(datos);
    pintarRecomendacion(datos);
    pintarMapa(datos);
    pintarCoropleta(datos);
    document.querySelectorAll('.fuente').forEach(e => e.textContent = `Periodo ${periodo(datos.kpis)}. ${P.fuente_datos}`);
    aplicarLimites();
    await cargarRecientes();
    huella = nueva;
  }
  if (!formularioListo) {
    await prepararFormulario();
    formularioListo = true;
  }
  ajustarMapas();
  $('actualizacion').className = 'vivo';
  $('actualizacion').textContent = `Última consulta: ${new Date().toLocaleTimeString('es-MX')} · se repite cada ${P.refresco_seg} s`;
  $('estado').innerHTML = '';
}

async function ciclo() {
  clearTimeout(temporizador);
  try {
    await refrescar();
  } catch (error) {
    $('estado').innerHTML = `<div class="callout callout-red">No se pudo consultar la base; se conserva la última información recibida. ${esc(error.message)}</div>`;
    $('actualizacion').className = 'vivo caido';
  }
  clearTimeout(temporizador);
  temporizador = setTimeout(ciclo, (P.refresco_seg ?? REINTENTO_SEG) * 1000);
}

// ── NAVEGACIÓN Y ARRANQUE ───────────────────────────────────────────────
function mostrarPagina() {
  const n = /^#p([1-3])$/.exec(location.hash)?.[1] ?? '1';
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('active', p.id === 'page' + n));
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.page === n));
  ajustarMapas();
}

function iniciar() {
  document.querySelectorAll('.tab').forEach(b => b.addEventListener('click', () => location.hash = 'p' + b.dataset.page));
  window.addEventListener('hashchange', mostrarPagina);
  mostrarPagina();
  try {
    mapaIncidentes = crearMapa('mapaIncidentes');
    mapaIc = crearMapa('mapaIc');
    mapaRegistro = crearMapa('mapaRegistro');
    capaIncidentes = L.layerGroup().addTo(mapaIncidentes);
    capaIc = L.layerGroup().addTo(mapaIc);
  } catch (error) {
    $('estado').innerHTML = `<div class="callout callout-red">No se pudo cargar el dashboard: ${esc(error.message)}</div>`;
    return;
  }
  ciclo();
}

iniciar();
