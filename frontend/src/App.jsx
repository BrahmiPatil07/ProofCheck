import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import ProtectedRoute from "./components/ProtectedRoute";
import { AuthProvider } from "./context/AuthContext";
import DashboardPage from "./pages/DashboardPage";
import HomePage from "./pages/HomePage";
import LoginPage from "./pages/LoginPage";
import PrivacyTermsPage from "./pages/PrivacyTermsPage";
import ReferencesPage from "./pages/ReferencesPage";
import RegisterPage from "./pages/RegisterPage";
import VerificationReportPage from "./pages/VerificationReportPage";

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Layout>
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/privacy-terms" element={<PrivacyTermsPage />} />
            <Route path="/privacy" element={<Navigate to="/privacy-terms" replace />} />
            <Route path="/terms" element={<Navigate to="/privacy-terms" replace />} />
            <Route
              path="/dashboard"
              element={
                <ProtectedRoute>
                  <DashboardPage />
                </ProtectedRoute>
              }
            />
            <Route
              path="/references"
              element={
                <ProtectedRoute>
                  <ReferencesPage />
                </ProtectedRoute>
              }
            />
            <Route
              path="/verifications/:id"
              element={
                <ProtectedRoute>
                  <VerificationReportPage />
                </ProtectedRoute>
              }
            />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Layout>
      </BrowserRouter>
    </AuthProvider>
  );
}
