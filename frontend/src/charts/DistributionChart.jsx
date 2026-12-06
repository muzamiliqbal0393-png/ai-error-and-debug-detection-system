import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { EmptyState } from '../components/UI'
import { ChartNoAxesColumn } from 'lucide-react'

export const CHART_COLORS = { syntax: '#8b7cff', runtime: '#f97376', logic: '#f4ad4e', security: '#e959c7', no_error: '#42c795', critical: '#f45d68', high: '#fb8b58', medium: '#f4bd4e', low: '#55a7f8' }

export function CategoryChart({ data = {}, type = 'bar', height = 240 }) {
  const items = Object.entries(data).filter(([, value]) => value > 0).map(([name, value]) => ({ name: name.replace('_', ' '), value, key: name }))
  if (!items.length) return <EmptyState compact icon={ChartNoAxesColumn} title="No chart data yet" description="Charts are generated from persisted analyses, never sample metrics." />
  return <div style={{ width: '100%', height }}><ResponsiveContainer>
    {type === 'pie' ? <PieChart><Pie data={items} dataKey="value" nameKey="name" innerRadius="60%" outerRadius="85%" paddingAngle={4} stroke="none">{items.map((item) => <Cell key={item.key} fill={CHART_COLORS[item.key] || '#8b7cff'} />)}</Pie><Tooltip contentStyle={{ background: '#ffffff', border: '1px solid #e1d8ec', borderRadius: 10, color: '#30263d', boxShadow: '0 10px 30px rgba(49,29,91,.12)' }} /></PieChart> :
      <BarChart data={items} margin={{ top: 12, right: 8, left: -20, bottom: 0 }}><CartesianGrid stroke="#e8e1f0" vertical={false} /><XAxis dataKey="name" stroke="#81768d" tickLine={false} axisLine={false} /><YAxis allowDecimals={false} stroke="#81768d" tickLine={false} axisLine={false} /><Tooltip cursor={{ fill: '#7242e808' }} contentStyle={{ background: '#ffffff', border: '1px solid #e1d8ec', borderRadius: 10, color: '#30263d' }} /><Bar dataKey="value" radius={[6, 6, 0, 0]}>{items.map((item) => <Cell key={item.key} fill={CHART_COLORS[item.key] || '#8b7cff'} />)}</Bar></BarChart>}
  </ResponsiveContainer></div>
}

export function LossChart({ epochs = [] }) {
  if (!epochs.length) return <EmptyState compact icon={ChartNoAxesColumn} title="No epoch data" description="Loss curves appear after a real trainer emits epoch events." />
  const data = epochs.map((item) => ({ epoch: item.epoch, training: item.train?.loss, validation: item.validation?.loss }))
  return <div style={{ width: '100%', height: 270 }}><ResponsiveContainer><LineChart data={data} margin={{ top: 15, right: 15, left: -10, bottom: 0 }}><CartesianGrid stroke="#e8e1f0" vertical={false} /><XAxis dataKey="epoch" stroke="#81768d" tickLine={false} /><YAxis stroke="#81768d" tickLine={false} /><Tooltip contentStyle={{ background: '#ffffff', border: '1px solid #e1d8ec', borderRadius: 10, color: '#30263d' }} /><Line type="monotone" dataKey="training" stroke="#8b7cff" strokeWidth={2.5} dot={{ r: 4 }} /><Line type="monotone" dataKey="validation" stroke="#42c795" strokeWidth={2.5} dot={{ r: 4 }} /></LineChart></ResponsiveContainer></div>
}
