// The charting library is large and only the AI usage dashboard needs it, so
// it lives in its own module and is imported on demand from that dashboard.
// Keeping it out of the admin console bundle makes every other admin page
// load much faster.
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { init, use } from 'echarts/core'
import { SVGRenderer } from 'echarts/renderers'

use([BarChart, LineChart, GridComponent, TooltipComponent, SVGRenderer])

export { init }
