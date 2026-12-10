import { lazy, Suspense } from 'react'
import { Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import RequireAccount from './components/RequireAccount'
import { AuthProvider } from './context/AuthContext'
import { LoadingState } from './components/UI'

const Landing = lazy(() => import('./pages/Landing'))
const Login = lazy(() => import('./pages/Login'))
const ForgotPassword = lazy(() => import('./pages/ForgotPassword'))
const Dashboard = lazy(() => import('./pages/Dashboard'))
const Analyzer = lazy(() => import('./pages/Analyzer'))
const Results = lazy(() => import('./pages/Results'))
// Temporarily paused MLOps / admin pages (files retained in frontend/src/pages)
// const ReviewQueue = lazy(() => import('./pages/ReviewQueue'))
const History = lazy(() => import('./pages/History'))
// const Training = lazy(() => import('./pages/Training'))
// const Datasets = lazy(() => import('./pages/Datasets'))
const About = lazy(() => import('./pages/About'))
const ProjectUpload = lazy(() => import('./pages/ProjectUpload'))
// const Evaluation = lazy(() => import('./pages/Evaluation'))
// const Settings = lazy(() => import('./pages/Settings'))

export default function App() {
  return <AuthProvider>
    <Suspense fallback={<LoadingState full label="Loading workspace…" />}>
      <Routes>
        {/* public */}
        <Route path="/" element={<Landing />} />
        <Route path="/login" element={<Login mode="login" />} />
        <Route path="/register" element={<Login mode="register" />} />
        <Route path="/forgot" element={<ForgotPassword mode="forgot" />} />
        <Route path="/reset" element={<ForgotPassword mode="reset" />} />

        {/* guest-accessible workspace; downloading fixed files requires sign-up */}
        <Route element={<Layout />}>
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/analyzer" element={<Analyzer />} />
          <Route path="/analysis/:id" element={<Results />} />
          <Route path="/history" element={<History />} />
          <Route path="/project" element={<ProjectUpload />} />
          <Route path="/about" element={<About />} />
        </Route>

        {/* Paused routes kept for future activation behind RequireAccount */}
        {/* <Route element={<RequireAccount><Layout /></RequireAccount>}>
          <Route path="/review" element={<ReviewQueue />} />
          <Route path="/training" element={<Training />} />
          <Route path="/datasets" element={<Datasets />} />
          <Route path="/evaluation" element={<Evaluation />} />
          <Route path="/settings" element={<Settings />} />
        </Route> */}

        <Route path="*" element={<Landing />} />
      </Routes>
    </Suspense>
  </AuthProvider>
}
