/**
 * Archival Observatory ECharts Theme (Design Guide v2.6.0)
 * UI inks inherit almanac.css; data pigments and ramps follow §7.
 * Typography: Newsreader + Noto Serif SC (editorial), IBM Plex Mono (tabular/axes)
 *
 * Compatible with plain <script> tags (GitHub Pages static sites) and CommonJS/ESM bundlers.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    const exported = factory();
    root.ARCHIVAL_THEME_NAME = exported.THEME_NAME;
    root.ARCHIVAL_TOKENS = exported.ARCHIVAL_TOKENS;
    root.ARCHIVAL_ECHARTS_THEME = exported.ARCHIVAL_ECHARTS_THEME;
    root.registerArchivalTheme = exported.registerArchivalTheme;
    if (root.echarts) {
      exported.registerArchivalTheme(root.echarts);
    }
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const THEME_NAME = 'archival-observatory';

  const FONTS = {
    serif: "'Newsreader', 'Noto Serif SC', Georgia, 'Times New Roman', serif",
    mono: "'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
  };

  const vars = typeof document !== 'undefined' ? getComputedStyle(document.documentElement) : null;
  const css = (name, fallback) => vars?.getPropertyValue(name).trim() || fallback;
  const INK = {
    paper: css('--bg-page', '#faf9f5'),
    paperElevated: css('--bg-surface', '#ffffff'),
    paperInset: css('--bg-subtle', '#f2f1ee'),
    primary: css('--ink-primary', '#181619'),
    secondary: css('--ink-secondary', '#4a4e54'),
    muted: css('--ink-muted', '#626971'),
    rule: css('--border-hairline', '#ddd9d0'),
    ruleFaint: css('--border-grid', '#ece9e2'),
    ruleStrong: css('--ink-muted', '#626971'),
  };
  const cobalt = css('--accent-cobalt', '#1b4d89');
  const data = [
    css('--accent-cobalt-vivid', '#2470c4'), css('--accent-coral', '#cf6b5b'),
    css('--accent-plum', '#5c4c69'), css('--accent-steel-soft', '#6b9bb3'),
    css('--accent-ochre-vivid', '#a47439'), css('--accent-umber', '#443b1c'),
  ];
  const style = (color, fill, lineStyle, label) => ({color, fill, border: color, lineStyle, label});
  const ARCHIVAL_TOKENS = {
    fonts: FONTS,
    ink: INK,
    domains: {
      algorithm: data[0], data: data[1], evaluation: data[2], infrastructure: data[3],
      cross_domain: INK.secondary, not_disclosed: INK.muted,
    },
    palette: data,
    stances: {
      adopted_production: style(cobalt, css('--wash-cobalt', '#dde8f5'), 'solid', 'Adopted (Production)'),
      ablated_rejected: style(css('--accent-terracotta-deep', '#9e3b2e'), css('--wash-coral', '#f8e0d8'), 'dashed', 'Ablated / Rejected'),
      baseline_compared: style(css('--accent-plum', '#5c4c69'), css('--wash-plum', '#e8e2ee'), 'dotted', 'Baseline Compared'),
      cited_only: style(INK.secondary, INK.paperInset, 'dotted', 'Cited Only'),
      not_disclosed: style(INK.muted, INK.paperInset, 'dashed', 'Not Disclosed'),
    },
    ramps: {
      prussian: [INK.paper, '#eaf1f8', '#9ec0d6', data[3], data[0], cobalt, INK.primary],
      ochre: [INK.paper, '#fbf5e4', '#e8b48a', data[1], '#b54b3c', data[5]],
      diverging: [cobalt, data[0], data[3], INK.paper, '#e8a598', data[1], '#9e3b2e'],
    },

    // Research Radar maturity ring labels (inner -> outer or outer -> inner)
    radarRings: [
      { id: 'infra_commoditized', label: 'Infra Commoditized' },
      { id: 'industry_standard', label: 'Industry Standard' },
      { id: 'early_flagship', label: 'Early Flagship' },
      { id: 'academic_frontier', label: 'Academic Frontier' },
    ],
  };

  // Shared axis style to enforce editorial minimalism & tabular mono ticks
  const baseAxis = {
    axisLine: {
      show: true,
      lineStyle: {
        color: INK.ruleStrong,
        width: 1,
      },
    },
    axisTick: {
      show: true,
      length: 4,
      lineStyle: {
        color: INK.ruleStrong,
        width: 1,
      },
    },
    axisLabel: {
      show: true,
      color: INK.secondary,
      fontFamily: FONTS.mono,
      fontSize: 11,
      margin: 10,
    },
    splitLine: {
      show: true,
      lineStyle: {
        color: [INK.ruleFaint],
        width: 1,
        type: 'solid',
      },
    },
    splitArea: {
      show: false,
    },
    nameTextStyle: {
      color: INK.secondary,
      fontFamily: FONTS.serif,
      fontSize: 12,
      fontStyle: 'italic',
      padding: [0, 0, 4, 0],
    },
  };

  const ARCHIVAL_ECHARTS_THEME = {
    color: ARCHIVAL_TOKENS.palette,
    backgroundColor: 'transparent',

    textStyle: {
      fontFamily: FONTS.serif,
      color: INK.primary,
      fontSize: 13,
    },

    animation: false, // Respect reduced motion; keep verified snapshots immediately legible.
    animationEasing: 'cubicOut',

    title: {
      left: 0,
      top: 0,
      itemGap: 4,
      textStyle: {
        fontFamily: FONTS.serif,
        fontSize: 17,
        fontWeight: 500,
        color: INK.primary,
      },
      subtextStyle: {
        fontFamily: FONTS.mono,
        fontSize: 11,
        color: INK.muted,
      },
    },

    legend: {
      icon: 'circle',
      itemWidth: 9,
      itemHeight: 9,
      itemGap: 14,
      textStyle: {
        fontFamily: FONTS.serif,
        fontSize: 12.5,
        color: INK.secondary,
      },
      pageIconColor: cobalt,
      pageIconInactiveColor: INK.rule,
      pageTextStyle: {
        fontFamily: FONTS.mono,
        fontSize: 11,
        color: INK.muted,
      },
    },

    grid: {
      top: 48,
      right: 20,
      bottom: 40,
      left: 52,
      containLabel: true,
    },

    tooltip: {
      renderMode: 'richText',
      confine: true,
      backgroundColor: INK.paperElevated,
      borderColor: INK.ruleStrong,
      borderWidth: 1,
      padding: [10, 12],
      textStyle: {
        fontFamily: FONTS.serif,
        fontSize: 12.5,
        color: INK.primary,
      },
      axisPointer: {
        lineStyle: {
          color: cobalt,
          width: 1,
          type: 'dashed',
        },
        crossStyle: {
          color: cobalt,
          width: 1,
          type: 'dashed',
        },
        label: {
          backgroundColor: cobalt,
          color: INK.paperElevated,
          fontFamily: FONTS.mono,
          fontSize: 10.5,
          borderRadius: 2,
        },
      },
    },

    categoryAxis: {
      ...baseAxis,
      splitLine: {
        show: false,
      },
    },

    valueAxis: {
      ...baseAxis,
      axisLine: {
        show: false,
      },
      axisTick: {
        show: false,
      },
    },

    logAxis: {
      ...baseAxis,
      axisLine: {
        show: false,
      },
      axisTick: {
        show: false,
      },
    },

    timeAxis: {
      ...baseAxis,
      splitLine: {
        show: true,
        lineStyle: {
          color: [INK.ruleFaint],
          type: 'dotted',
        },
      },
    },

    // Polar / Radar styling for Research Radar & Star-Map celestial rings
    polar: {
      radius: '74%',
    },
    angleAxis: {
      axisLine: {
        lineStyle: { color: INK.rule, width: 1 },
      },
      axisTick: { show: false },
      axisLabel: {
        color: INK.secondary,
        fontFamily: FONTS.serif,
        fontSize: 12,
        fontWeight: 500,
      },
      splitLine: {
        show: true,
        lineStyle: { color: INK.ruleFaint, width: 1, type: 'dashed' },
      },
    },
    radiusAxis: {
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        color: INK.muted,
        fontFamily: FONTS.mono,
        fontSize: 10,
      },
      splitLine: {
        show: true,
        lineStyle: { color: INK.rule, width: 1, type: 'solid' },
      },
    },

    line: {
      symbol: 'circle',
      symbolSize: 6,
      smooth: false,
      lineStyle: {
        width: 2,
      },
      itemStyle: {
        borderColor: INK.paper,
        borderWidth: 1.5,
      },
      emphasis: {
        focus: 'series',
        lineStyle: { width: 2.6 },
      },
    },

    bar: {
      barMaxWidth: 28,
      itemStyle: {
        borderRadius: [1.5, 1.5, 0, 0],
        borderColor: INK.paper,
        borderWidth: 0.5,
      },
    },

    scatter: {
      symbol: 'circle',
      itemStyle: {
        opacity: 0.86,
        borderColor: INK.paperElevated,
        borderWidth: 1,
      },
      emphasis: {
        scale: 1.25,
        itemStyle: {
          opacity: 1,
          borderColor: INK.primary,
          borderWidth: 1.5,
        },
      },
    },

    graph: {
      color: ARCHIVAL_TOKENS.palette,
      lineStyle: {
        color: INK.ruleStrong,
        width: 1,
        opacity: 0.55,
        curveness: 0.16,
      },
      itemStyle: {
        borderColor: INK.paperElevated,
        borderWidth: 1.2,
      },
      label: {
        color: INK.primary,
        fontFamily: FONTS.serif,
        fontSize: 11.5,
      },
      emphasis: {
        focus: 'adjacency',
        lineStyle: {
          width: 2,
          opacity: 0.95,
        },
      },
    },

    heatmap: {
      itemStyle: {
        borderColor: INK.paper,
        borderWidth: 1.5,
      },
      label: {
        fontFamily: FONTS.mono,
        fontSize: 10.5,
      },
    },

    visualMap: {
      inRange: {
        color: ARCHIVAL_TOKENS.ramps.prussian,
      },
      textStyle: {
        fontFamily: FONTS.mono,
        fontSize: 10.5,
        color: INK.secondary,
      },
      itemWidth: 12,
      itemHeight: 96,
    },

    dataZoom: {
      backgroundColor: INK.paperInset,
      dataBackgroundColor: INK.rule,
      fillerColor: css('--wash-cobalt', '#dde8f5'),
      borderColor: INK.rule,
      handleColor: cobalt,
      handleSize: '90%',
      textStyle: {
        fontFamily: FONTS.mono,
        fontSize: 10,
        color: INK.secondary,
      },
    },

    toolbox: {
      iconStyle: {
        borderColor: INK.muted,
        borderWidth: 1.2,
      },
      emphasis: {
        iconStyle: {
          borderColor: cobalt,
        },
      },
    },

    markLine: {
      symbol: ['none', 'none'],
      lineStyle: {
        color: INK.muted,
        type: 'dashed',
        width: 1,
      },
      label: {
        fontFamily: FONTS.mono,
        fontSize: 10,
        color: INK.secondary,
        backgroundColor: INK.paperElevated,
        padding: [2, 5],
        borderColor: INK.rule,
        borderWidth: 1,
      },
    },

    markPoint: {
      label: {
        fontFamily: FONTS.mono,
        fontSize: 10,
        color: INK.paperElevated,
      },
    },
  };

  /**
   * Register theme on any ECharts instance and return theme name.
   */
  function registerArchivalTheme(echartsInstance) {
    if (echartsInstance && typeof echartsInstance.registerTheme === 'function') {
      echartsInstance.registerTheme(THEME_NAME, ARCHIVAL_ECHARTS_THEME);
    }
    return THEME_NAME;
  }

  return {
    THEME_NAME,
    ARCHIVAL_TOKENS,
    ARCHIVAL_ECHARTS_THEME,
    registerArchivalTheme,
  };
});

