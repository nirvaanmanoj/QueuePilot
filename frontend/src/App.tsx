import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Link, Route, Routes } from "react-router";

import { Layout } from "./components/Layout";
import { AddTask } from "./pages/AddTask";
import { DeadLetter } from "./pages/DeadLetter";
import { JobDetail } from "./pages/JobDetail";
import { Jobs } from "./pages/Jobs";
import { Overview } from "./pages/Overview";
import { Workers } from "./pages/Workers";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      // Keep showing the last good data while a refresh is in flight.
      placeholderData: (previous: unknown) => previous,
    },
  },
});

function NotFound() {
  return (
    <div className="py-16 text-center">
      <h1 className="text-lg font-semibold">Page not found</h1>
      <Link to="/" className="underline underline-offset-4">Back to overview</Link>
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Overview />} />
            <Route path="jobs" element={<Jobs />} />
            <Route path="jobs/:id" element={<JobDetail />} />
            <Route path="dead-letter" element={<DeadLetter />} />
            <Route path="submit" element={<AddTask />} />
            <Route path="workers" element={<Workers />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
