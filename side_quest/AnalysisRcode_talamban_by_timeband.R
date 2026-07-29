# ========================================================================
# SIDE TRACK: Talamban–Cabangcalan bottleneck — time-band comparison
#
# Compares all base study scenarios (no PUV-scaled variants) at the
# corridor bottleneck junction:
#   base_offpeak_1/2, base_normal_1/2/3, base_peak_1/2
#   fixed / actuated on every band; Cab PPO eval runs only under normal_1
#
# KPIs (aligned with research detector layout):
#   E1 induction loops  — e1_cab_*  (flow, speed, occupancy)
#   E2 lane-area queues — e2_cab_*  (occupancy, speed)
#
# Prereq:  python scripts/exploratory/stage_for_r_analysis.py --all-runs
# Run:     Rscript side_quest/AnalysisRcode_talamban_by_timeband.R
# Outputs: side_quest/r_staging/analysis_talamban_timeband/
#
# Sibling of AnalysisRcode_talamban_bottleneck.R (PUV scaling sensitivity).
# ========================================================================

if (nzchar(Sys.getenv("R_LIBS_USER"))) .libPaths(c(Sys.getenv("R_LIBS_USER"), .libPaths()))
library(dplyr)
library(tidyr)
library(ggplot2)
library(bnlearn)

staging_root <- "D:/sumo-msit-research/side_quest/r_staging"
manifest_path <- file.path(staging_root, "manifest.csv")
if (!file.exists(manifest_path)) {
  stop(paste0("manifest.csv not found at ", manifest_path,
              "\nRun first:  python scripts/exploratory/stage_for_r_analysis.py --all-runs"))
}

JUNCTION_LABEL <- "Bottleneck / Cabangcalan / Talamban"
BASE_SCENARIOS <- c(
  "base_offpeak_1", "base_offpeak_2",
  "base_normal_1",  "base_normal_2",  "base_normal_3",
  "base_peak_1",    "base_peak_2"
)
SCENARIO_LABELS <- c(
  "base_offpeak_1" = "Off-peak 1",
  "base_offpeak_2" = "Off-peak 2",
  "base_normal_1"  = "Normal 1",
  "base_normal_2"  = "Normal 2",
  "base_normal_3"  = "Normal 3",
  "base_peak_1"    = "Peak 1",
  "base_peak_2"    = "Peak 2"
)
# Cab junction PPO eval runs (normal_1 only); legacy ppo_base_* staging folders.
PPO_CAB_SCENARIOS <- c("ppo_cab_base_normal_1", "ppo_base_normal_1")
PPO_PARENT_SCENARIO <- "base_normal_1"
JUNCTION_TAG <- "cab"
PPO_RUN_RE <- paste0("_", JUNCTION_TAG, "_(seed[0-9]+(_[0-9]+)?_final_)?ppo_")
CAB_E1 <- c(
  "e1_cab_a_left", "e1_cab_a_right",
  "e1_cab_b_left", "e1_cab_b_right",
  "e1_cab_c_left", "e1_cab_c_right"
)
CAB_E2 <- c(
  "e2_cab_a_left", "e2_cab_a_right",
  "e2_cab_b_left", "e2_cab_b_right",
  "e2_cab_c_left", "e2_cab_c_right"
)

out_dir <- file.path(staging_root, "analysis_talamban_timeband")
if (!dir.exists(out_dir)) dir.create(out_dir, recursive = TRUE)

manifest <- read.csv(manifest_path, stringsAsFactors = FALSE) %>%
  filter(!grepl("puv_scaled", scenario)) %>%
  filter(scenario %in% BASE_SCENARIOS | scenario %in% PPO_CAB_SCENARIOS) %>%
  filter(
    scenario %in% PPO_CAB_SCENARIOS |
      grepl(paste0("_", JUNCTION_TAG, "_(seed[0-9]+(_[0-9]+)?_final_)?(fixed|actuated|ppo)_"), run) |
      (!grepl("_(cab|usc1|usc2|usc3)_(fixed|actuated|ppo)_", run) & !grepl("_ppo_", run))
  )
cat(sprintf("\nRuns in scope: %d across %d scenarios\n",
            nrow(manifest), length(unique(manifest$scenario))))
cat("Runs per scenario:\n")
print(table(manifest$scenario))

signal_from_run <- function(scenario, run) {
  if (scenario %in% PPO_CAB_SCENARIOS || grepl(PPO_RUN_RE, run)) return("ppo")
  if (grepl("_actuated_", run)) return("actuated")
  if (grepl("_ppo_", run)) return("ppo")
  "fixed"
}

timeband_scenario_from_run <- function(scenario) {
  if (scenario %in% PPO_CAB_SCENARIOS) PPO_PARENT_SCENARIO else scenario
}

theme_timeband <- function() {
  theme_minimal() +
    theme(axis.text.x = element_text(angle = 30, hjust = 1))
}

# ------------------------------------------------------------------------
# 1. Extract junction-level E1/E2 KPIs per 15-min bin
# ------------------------------------------------------------------------
aggregate_puj <- function(puj_csv, bin_seconds) {
  if (!file.exists(puj_csv)) return(NULL)
  puj <- read.csv(puj_csv, stringsAsFactors = FALSE)
  if (nrow(puj) == 0) return(NULL)
  puj %>%
    mutate(interval_start_s = floor(depart_time / bin_seconds) * bin_seconds) %>%
    group_by(interval_start_s) %>%
    summarise(puj_count = n(),
              stop_duration = sum(total_stop_duration, na.rm = TRUE),
              .groups = "drop")
}

process_run <- function(detector_csv, puj_csv, bin_seconds = 900) {
  if (!file.exists(detector_csv)) return(NULL)
  d <- read.csv(detector_csv, stringsAsFactors = FALSE)

  e1 <- d %>%
    filter(detector_id %in% CAB_E1) %>%
    mutate(
      interval_start_s = floor(interval_start_s / bin_seconds) * bin_seconds,
      e1_flow = suppressWarnings(as.numeric(e1_flow)),
      e1_speed = suppressWarnings(as.numeric(e1_speed)),
      e1_occupancy_pct = suppressWarnings(as.numeric(e1_occupancy_pct))
    ) %>%
    group_by(interval_start_s) %>%
    summarise(
      e1_flow = mean(e1_flow, na.rm = TRUE),
      e1_speed = mean(e1_speed, na.rm = TRUE),
      e1_occupancy_pct = mean(e1_occupancy_pct, na.rm = TRUE),
      .groups = "drop"
    )

  e2 <- d %>%
    filter(detector_id %in% CAB_E2) %>%
    mutate(
      interval_start_s = floor(interval_start_s / bin_seconds) * bin_seconds,
      e2_occupancy_pct = suppressWarnings(as.numeric(e2_occupancy_pct)),
      e2_speed = suppressWarnings(as.numeric(e2_speed))
    ) %>%
    group_by(interval_start_s) %>%
    summarise(
      e2_occupancy_pct = mean(e2_occupancy_pct, na.rm = TRUE),
      e2_speed = mean(e2_speed, na.rm = TRUE),
      .groups = "drop"
    )

  if (nrow(e1) == 0 && nrow(e2) == 0) return(NULL)

  merged <- full_join(e1, e2, by = "interval_start_s")
  puj_df <- aggregate_puj(puj_csv, bin_seconds)
  if (!is.null(puj_df)) {
    merged <- merged %>%
      left_join(puj_df, by = "interval_start_s") %>%
      mutate(puj_count = ifelse(is.na(puj_count), 0, puj_count),
             stop_duration = ifelse(is.na(stop_duration), 0, stop_duration))
  } else {
    merged$puj_count <- 0
    merged$stop_duration <- 0
  }
  merged
}

all_data <- data.frame()
for (i in seq_len(nrow(manifest))) {
  tmp <- process_run(manifest$detector_csv[i], manifest$puj_csv[i], 900)
  if (!is.null(tmp) && nrow(tmp) > 0) {
    tmp$scenario <- timeband_scenario_from_run(manifest$scenario[i])
    tmp$run <- manifest$run[i]
    tmp$signal <- signal_from_run(manifest$scenario[i], manifest$run[i])
    all_data <- bind_rows(all_data, tmp)
  }
}

present_scenarios <- intersect(BASE_SCENARIOS, unique(all_data$scenario))
if (length(present_scenarios) == 0) {
  stop("No Talamban runs found for base time-band scenarios. Stage more runs first.")
}

all_data <- all_data %>%
  filter(scenario %in% present_scenarios) %>%
  mutate(
    time_band = factor(
      scenario,
      levels = present_scenarios,
      labels = unname(SCENARIO_LABELS[present_scenarios])
    ),
    hour = (interval_start_s / 3600) %% 24
  ) %>%
  filter(!is.na(e1_occupancy_pct) | !is.na(e2_occupancy_pct))

cat(sprintf("Total 15-min bins: %d\n", nrow(all_data)))
write.csv(all_data, file.path(out_dir, "talamban_timeband_raw.csv"), row.names = FALSE)

# ------------------------------------------------------------------------
# 2. Scenario summary (run-level means, then aggregate across seeds)
# ------------------------------------------------------------------------
run_summary <- all_data %>%
  group_by(scenario, time_band, run, signal) %>%
  summarise(
    mean_e1_flow = mean(e1_flow, na.rm = TRUE),
    mean_e1_speed = mean(e1_speed, na.rm = TRUE),
    mean_e1_occ = mean(e1_occupancy_pct, na.rm = TRUE),
    p95_e1_occ = quantile(e1_occupancy_pct, 0.95, na.rm = TRUE),
    mean_e2_occ = mean(e2_occupancy_pct, na.rm = TRUE),
    p95_e2_occ = quantile(e2_occupancy_pct, 0.95, na.rm = TRUE),
    mean_e2_speed = mean(e2_speed, na.rm = TRUE),
    mean_puj = mean(puj_count, na.rm = TRUE),
    .groups = "drop"
  )
write.csv(run_summary, file.path(out_dir, "talamban_timeband_run_summary.csv"), row.names = FALSE)

scenario_summary <- run_summary %>%
  group_by(scenario, time_band) %>%
  summarise(
    n_runs = n(),
    n_fixed = sum(signal == "fixed"),
    n_actuated = sum(signal == "actuated"),
    n_ppo = sum(signal == "ppo"),
    e1_flow_mean = mean(mean_e1_flow, na.rm = TRUE),
    e1_flow_sd = sd(mean_e1_flow, na.rm = TRUE),
    e1_speed_mean = mean(mean_e1_speed, na.rm = TRUE),
    e1_occ_mean = mean(mean_e1_occ, na.rm = TRUE),
    e1_occ_p95 = mean(p95_e1_occ, na.rm = TRUE),
    e2_occ_mean = mean(mean_e2_occ, na.rm = TRUE),
    e2_occ_p95 = mean(p95_e2_occ, na.rm = TRUE),
    e2_speed_mean = mean(mean_e2_speed, na.rm = TRUE),
    puj_mean = mean(mean_puj, na.rm = TRUE),
    .groups = "drop"
  )
write.csv(scenario_summary, file.path(out_dir, "talamban_timeband_scenario_summary.csv"), row.names = FALSE)

cat("\n===== Talamban–Cabangcalan time-band summary =====\n")
print(as.data.frame(scenario_summary))

# ------------------------------------------------------------------------
# 3. EDA plots — E1 vs E2 by time band
# ------------------------------------------------------------------------
plot_w <- 10
plot_h <- 5

p_e1_occ <- ggplot(all_data, aes(x = time_band, y = e1_occupancy_pct, fill = time_band)) +
  geom_boxplot(outlier.alpha = 0.3) +
  labs(title = "E1 occupancy at Talamban–Cabangcalan",
       subtitle = "Mean across e1_cab_* loops per 15-min bin",
       x = "Time band", y = "E1 occupancy (%)") +
  theme_timeband() + theme(legend.position = "none")
ggsave(file.path(out_dir, "TT_01_e1_occupancy_by_timeband.png"), p_e1_occ, width = plot_w, height = plot_h)

p_e2_occ <- ggplot(all_data, aes(x = time_band, y = e2_occupancy_pct, fill = time_band)) +
  geom_boxplot(outlier.alpha = 0.3) +
  labs(title = "E2 queue occupancy at Talamban–Cabangcalan",
       subtitle = "Mean across e2_cab_* lane-area detectors per 15-min bin",
       x = "Time band", y = "E2 occupancy (%)") +
  theme_timeband() + theme(legend.position = "none")
ggsave(file.path(out_dir, "TT_02_e2_occupancy_by_timeband.png"), p_e2_occ, width = plot_w, height = plot_h)

p_e1_flow <- ggplot(all_data, aes(x = time_band, y = e1_flow, fill = time_band)) +
  geom_boxplot(outlier.alpha = 0.3) +
  labs(title = "E1 flow at Talamban–Cabangcalan",
       x = "Time band", y = "Flow (veh/h per loop avg)") +
  theme_timeband() + theme(legend.position = "none")
ggsave(file.path(out_dir, "TT_03_e1_flow_by_timeband.png"), p_e1_flow, width = plot_w, height = plot_h)

p_speed <- ggplot(
  all_data %>% select(time_band, e1_speed, e2_speed) %>%
    pivot_longer(c(e1_speed, e2_speed), names_to = "detector", values_to = "speed"),
  aes(x = time_band, y = speed, fill = detector)
) +
  geom_boxplot(outlier.alpha = 0.2, position = position_dodge(0.8)) +
  scale_fill_manual(values = c("e1_speed" = "steelblue", "e2_speed" = "darkorange"),
                    labels = c("E1 speed", "E2 speed")) +
  labs(title = "Speed at Talamban–Cabangcalan (E1 vs E2)",
       x = "Time band", y = "Speed (m/s)", fill = "") +
  theme_timeband()
ggsave(file.path(out_dir, "TT_04_speed_e1_vs_e2_by_timeband.png"), p_speed, width = 11, height = plot_h)

p_scatter <- ggplot(all_data, aes(x = e1_occupancy_pct, y = e2_occupancy_pct, color = time_band)) +
  geom_point(alpha = 0.35, size = 1.5) +
  geom_smooth(method = "loess", se = FALSE, linewidth = 0.8) +
  labs(title = "E1 vs E2 occupancy — bottleneck coupling",
       x = "E1 occupancy (%)", y = "E2 queue occupancy (%)", color = "Time band") +
  theme_minimal()
ggsave(file.path(out_dir, "TT_05_e1_vs_e2_scatter.png"), p_scatter, width = 10, height = 6)

p_puj <- ggplot(all_data, aes(x = puj_count, y = e2_occupancy_pct, color = time_band)) +
  geom_point(alpha = 0.3, size = 1.2) +
  geom_smooth(method = "loess", se = TRUE, linewidth = 0.7) +
  labs(title = "PUJ departures vs E2 queue occupancy",
       x = "PUJ count (network, per 15 min)", y = "E2 occupancy (%)", color = "Time band") +
  theme_minimal()
ggsave(file.path(out_dir, "TT_06_puj_vs_e2_occ.png"), p_puj, width = 10, height = 6)

bar_df <- scenario_summary %>%
  select(time_band, e1_occ_mean, e2_occ_mean) %>%
  pivot_longer(c(e1_occ_mean, e2_occ_mean), names_to = "metric", values_to = "value")
p_bar <- ggplot(bar_df, aes(x = time_band, y = value, fill = metric)) +
  geom_col(position = position_dodge(0.8), width = 0.7) +
  geom_text(aes(label = sprintf("%.1f", value)), position = position_dodge(0.8), vjust = -0.3, size = 3) +
  scale_fill_manual(values = c("e1_occ_mean" = "steelblue", "e2_occ_mean" = "darkorange"),
                    labels = c("E1 occ mean", "E2 occ mean")) +
  labs(title = "Mean occupancy at bottleneck by time band",
       x = "Time band", y = "Occupancy (%)", fill = "") +
  theme_timeband()
ggsave(file.path(out_dir, "TT_07_mean_occ_bar.png"), p_bar, width = plot_w, height = plot_h)

# Fixed vs actuated vs PPO (PPO only on Normal 1)
p_sig <- ggplot(run_summary, aes(x = time_band, y = mean_e2_occ, fill = signal)) +
  geom_boxplot(outlier.alpha = 0.3) +
  labs(title = "E2 occupancy by time band and signal control",
       subtitle = "Cab PPO eval runs appear only under Normal 1",
       x = "Time band", y = "Run-mean E2 occupancy (%)", fill = "Signal") +
  theme_timeband()
ggsave(file.path(out_dir, "TT_08_e2_by_signal.png"), p_sig, width = plot_w, height = plot_h)

# Fixed vs actuated only — apples-to-apples across bands
run_fa <- run_summary %>% filter(signal %in% c("fixed", "actuated"))
if (nrow(run_fa) > 0) {
  p_sig_fa <- ggplot(run_fa, aes(x = time_band, y = mean_e2_occ, fill = signal)) +
    geom_boxplot(outlier.alpha = 0.3) +
    labs(title = "E2 occupancy by time band (fixed vs actuated only)",
         x = "Time band", y = "Run-mean E2 occupancy (%)", fill = "Signal") +
    theme_timeband()
  ggsave(file.path(out_dir, "TT_09_e2_by_signal_fixed_actuated.png"), p_sig_fa, width = plot_w, height = plot_h)
}

# ------------------------------------------------------------------------
# 4. Bayesian network — bottleneck congestion vs time band + PUJ/stop
#    Uses E2 occupancy as primary bottleneck indicator (queue length proxy).
# ------------------------------------------------------------------------
.qbreaks <- function(x) unique(quantile(x, probs = c(0, 1/3, 2/3, 1), na.rm = TRUE))
.cut3 <- function(x) {
  br <- .qbreaks(x)
  if (length(br) < 3) return(factor(rep("medium", length(x)), levels = c("low", "medium", "high")))
  labs <- c("low", "medium", "high")[seq_len(length(br) - 1)]
  factor(cut(x, breaks = br, include.lowest = TRUE, labels = labs), levels = c("low", "medium", "high"))
}

bn_rows <- all_data %>%
  filter(!is.na(e2_occupancy_pct)) %>%
  mutate(
    time_band = as.factor(time_band),
    signal = as.factor(signal),
    puj_cat = .cut3(puj_count),
    stop_cat = .cut3(stop_duration),
    e1_occ_cat = .cut3(e1_occupancy_pct),
    e2_occ_cat = .cut3(e2_occupancy_pct)
  ) %>%
  select(time_band, signal, puj_cat, stop_cat, e1_occ_cat, e2_occ_cat) %>%
  na.omit()

if (nrow(bn_rows) >= 50) {
  whitelist <- matrix(c(
    "time_band", "e2_occ_cat",
    "signal", "e2_occ_cat",
    "puj_cat", "e2_occ_cat",
    "stop_cat", "e2_occ_cat",
    "e1_occ_cat", "e2_occ_cat"
  ), ncol = 2, byrow = TRUE)
  colnames(whitelist) <- c("from", "to")
  bl <- list()
  for (v in c("time_band", "signal")) {
    for (u in c("e2_occ_cat", "e1_occ_cat", "puj_cat", "stop_cat", "time_band", "signal")) {
      if (u != v) bl[[length(bl) + 1]] <- c(u, v)
    }
  }
  bl[[length(bl) + 1]] <- c("e2_occ_cat", "puj_cat")
  bl[[length(bl) + 1]] <- c("e2_occ_cat", "stop_cat")
  bl[[length(bl) + 1]] <- c("e2_occ_cat", "e1_occ_cat")
  blacklist <- do.call(rbind, bl)
  colnames(blacklist) <- c("from", "to")

  set.seed(2026)
  boot_res <- boot.strength(bn_rows, R = 200, algorithm = "hc",
                            algorithm.args = list(whitelist = whitelist, blacklist = blacklist),
                            cpdag = FALSE)
  avg_dag <- averaged.network(boot_res, threshold = 0.85)
  fitted_bn <- bn.fit(avg_dag, data = bn_rows, method = "mle")

  png(file.path(out_dir, "TT_DAG_timeband.png"), width = 900, height = 650, res = 100)
  plot(avg_dag, main = "Talamban–Cabangcalan BN by time band (E2 high-occupancy target)")
  dev.off()

  dag_edges <- data.frame(
    from = arcs(avg_dag)[, 1], to = arcs(avg_dag)[, 2],
    strength = boot_res[match(paste(arcs(avg_dag)[, 1], arcs(avg_dag)[, 2]),
                              paste(boot_res$from, boot_res$to)), "strength"]
  )
  write.csv(dag_edges, file.path(out_dir, "talamban_timeband_dag_edges.csv"), row.names = FALSE)

  query_safe <- function(fitted, evidence_list, event_var, event_value, n = 5e4) {
    tryCatch({
      if (length(evidence_list) == 0) {
        smp <- rbn(fitted, n = n); mean(smp[[event_var]] == event_value, na.rm = TRUE)
      } else {
        smp <- cpdist(fitted, nodes = event_var, evidence = evidence_list, method = "lw", n = n)
        mean(smp[[event_var]] == event_value, na.rm = TRUE)
      }
    }, error = function(e) NA_real_)
  }

  band_levels <- levels(bn_rows$time_band)
  band_marg <- data.frame()
  for (b in band_levels) {
    p <- query_safe(fitted_bn, list(time_band = b), "e2_occ_cat", "high")
    band_marg <- rbind(band_marg, data.frame(time_band = b, prob_high_e2 = p))
  }
  write.csv(band_marg, file.path(out_dir, "talamban_timeband_p_high_e2_by_band.csv"), row.names = FALSE)

  p_bn <- ggplot(band_marg, aes(x = time_band, y = prob_high_e2, fill = time_band)) +
    geom_col(width = 0.6) +
    geom_text(aes(label = sprintf("%.2f", prob_high_e2)), vjust = -0.3) +
    ylim(0, 1) +
    labs(title = "P(High E2 occupancy) by time band — Talamban–Cabangcalan",
         x = "Time band", y = "P(High E2 queue occupancy)") +
    theme_timeband() + theme(legend.position = "none")
  ggsave(file.path(out_dir, "TT_10_bn_high_e2_by_timeband.png"), p_bn, width = plot_w, height = plot_h)

  cat("\nP(High E2 occupancy) by time band:\n")
  print(band_marg)
} else {
  cat("\nSkipping BN: insufficient rows (", nrow(bn_rows), ")\n", sep = "")
}

cat("\n===== Outputs saved to:", out_dir, "=====\n")
