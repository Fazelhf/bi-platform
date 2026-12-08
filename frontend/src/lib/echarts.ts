// Tree-shaken ECharts: register only the chart types + components we use,
// so the bundle is a fraction of the full ~1MB build. Import from here
// instead of "echarts".
import { use, init, graphic, registerMap } from "echarts/core";
import { BarChart, PieChart, LineChart, GaugeChart, HeatmapChart, MapChart, TreemapChart } from "echarts/charts";
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  VisualMapComponent,
  MarkLineComponent,
  MarkAreaComponent,
  GeoComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsType } from "echarts/core";
import type { EChartsOption } from "echarts";

use([
  BarChart,
  PieChart,
  LineChart,
  GaugeChart,
  HeatmapChart,
  MapChart,
  TreemapChart,
  GeoComponent,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  VisualMapComponent,
  MarkLineComponent,
  MarkAreaComponent,
  CanvasRenderer,
]);

export { init, graphic, registerMap };
export type { EChartsType, EChartsOption };
