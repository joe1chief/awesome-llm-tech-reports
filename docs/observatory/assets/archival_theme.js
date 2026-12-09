/**
 * Archival Observatory ECharts Theme (v2.2)
 * Palette: Parchment (#F8F6F0), Iron-Gall Ink (#1E242B), Prussian Blue (#1B3B5C)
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

  const INK = {
    paper: '#F8F6F0',
    paperElevated: '#FBF9F4',
    paperInset: '#F1EDE3',
    primary: '#1E242B',
    secondary: '#4E5660',
    muted: '#7A7F85',
    rule: '#D8D1C2',
    ruleFaint: '#E7E1D3',
    ruleStrong: '#B5AC9A',
  };

  // Core semantic tokens shared across Overview, Star-Map, Radar, and Briefs
  const ARCHIVAL_TOKENS = {
    fonts: FONTS,
    ink: INK,

    // 4 primary taxonomy domains
    domains: {
      algorithm: '#1B3B5C',      // Prussian Blue
      data: '#9A6B2F',           // Archival Ochre
      infrastructure: '#245C52', // Verdigris Teal
      evaluation: '#6E2C3E',     // Madder Burgundy
      cross_domain: '#4A4E69',   // Slate Indigo
      not_disclosed: '#A69F93',  // Warm Stone
    },

    // Extended categorical palette (8 print-safe, low-glare engraving inks)
    palette: [
      '#1B3B5C', // Prussian Blue
      '#9A6B2F', // Archival Ochre
      '#245C52', // Verdigris Teal
      '#6E2C3E', // Madder Burgundy
      '#4A6B8A', // Cerulean Slate
      '#B55239', // Venetian Vermilion
      '#5C6B47', // Olive Sage
      '#64597A', // Dusty Aubergine
    ],

    // 5-way adoption stance styling (for matrices, scatter, ego-networks)
    stances: {
      adopted_production: {
        color: '#1B3B5C',
        fill: 'rgba(27, 59, 92, 0.14)',
        border: '#1B3B5C',
        lineStyle: 'solid',
        label: 'Adopted (Production)',
      },
      ablated_rejected: {
        color: '#9B3B2E',
        fill: 'rgba(155, 59, 46, 0.10)',
        border: '#9B3B2E',
        lineStyle: 'dashed',
        label: 'Ablated / Rejected',
      },
      baseline_compared: {
        color: '#8C6D3F',
        fill: 'rgba(140, 109, 63, 0.10)',
        border: '#8C6D3F',
        lineStyle: 'dotted',
        label: 'Baseline Compared',
      },
      cited_only: {
        color: '#6E757C',
        fill: 'rgba(110, 117, 124, 0.08)',
        border: '#8E949A',
        lineStyle: 'dotted',
        label: 'Cited Only',
      },
      not_disclosed: {
        color: '#A69F93',
        fill: '#EFECE3',
        border: '#D8D1C2',
        lineStyle: 'dashed',
        label: 'Not Disclosed',
      },
    },

    // Sequential ramps for disclosure & coverage heatmaps
    ramps: {
      prussian: ['#F4F1E8', '#D7E0E8', '#98B1C7', '#4D7396', '#1B3B5C'],
      ochre: ['#F4F1E8', '#E9DEC8', '#D2B484', '#B5894C', '#825621'],
      diverging: ['#9B3B2E', '#D5A396', '#F4F1E8', '#8AA6BF', '#1B3B5C'],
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
        type: 'dashed',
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
        fontWeight: 600,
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
      pageIconColor: '#1B3B5C',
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
          color: '#1B3B5C',
          width: 1,
          type: 'dashed',
        },
        crossStyle: {
          color: '#1B3B5C',
          width: 1,
          type: 'dashed',
        },
        label: {
          backgroundColor: '#1B3B5C',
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
      dataBackgroundColor: '#DDD6C7',
      fillerColor: 'rgba(27, 59, 92, 0.14)',
      borderColor: INK.rule,
      handleColor: '#1B3B5C',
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
          borderColor: '#1B3B5C',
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

