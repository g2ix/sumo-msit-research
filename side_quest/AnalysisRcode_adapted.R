# ========================================================================
# ADAPTED copy of AnalysisRcode.R, wired to this repo's runs via the
# Python staging adapter (scripts/exploratory/stage_for_r_analysis.py).
#
# The ORIGINAL AnalysisRcode.R is left untouched. This copy only changes the
# DATA-LOADING section (1-3); the EDA (4), scenario DAGs (5), and global
# Bayesian network + inference (6) are kept identical to the professor's logic.
#
# Isolation: this script reads ONLY from the staging folder + the read-only
# .rou paths recorded in the manifest, and writes ONLY under the staging folder.
# It never touches data/generated or config.
#
# Prerequisite (run once, in a terminal, from the repo root):
#   python scripts/exploratory/stage_for_r_analysis.py --all-runs
# ========================================================================

# ------------------------------------------------------------------------
# 0. Load required packages
# ------------------------------------------------------------------------
# install.packages(c("dplyr", "tidyr", "ggplot2", "patchwork", "bnlearn"))
# (xml2 no longer needed: PUJ stops are pre-extracted into puj_stops.csv.)
# Ensure the user library (where packages were installed) is on the path.
if (nzchar(Sys.getenv("R_LIBS_USER"))) .libPaths(c(Sys.getenv("R_LIBS_USER"), .libPaths()))
library(dplyr)
library(tidyr)
library(ggplot2)
library(patchwork)
library(bnlearn)

# ------------------------------------------------------------------------
# 1. Paths: point at the staging folder produced by the Python adapter
# ------------------------------------------------------------------------
# CHANGE this if your repo lives elsewhere:
staging_root <- "D:/sumo-msit-research/side_quest/r_staging"

manifest_path <- file.path(staging_root, "manifest.csv")
if (!file.exists(manifest_path)) {
  stop(paste0(
    "manifest.csv not found at ", manifest_path,
    "\nRun first:  python scripts/exploratory/stage_for_r_analysis.py --all-runs"
  ))
}
manifest <- read.csv(manifest_path, stringsAsFactors = FALSE)

cat("\n===== Scenarios in manifest =====\n")
print(table(manifest$scenario))

# Create output directory for images and tables (inside staging, NOT in data/generated)
out_dir <- file.path(staging_root, "analysis_results_v2")
if (!dir.exists(out_dir)) dir.create(out_dir, recursive = TRUE)

# ------------------------------------------------------------------------
# 2. Loaders: read the staged detector CSV + pre-extracted PUJ stops CSV
# ------------------------------------------------------------------------
# Detector CSV columns: interval_start_s, e1_flow, e1_speed, e1_occupancy_pct,
#                       e2_occupancy_pct, e2_speed, ... (one row per detector per 300s bin)
# PUJ CSV columns:      vehicle_id, depart_time, total_stop_duration

aggregate_puj <- function(puj_csv, bin_seconds) {
  if (!file.exists(puj_csv)) return(NULL)
  puj <- read.csv(puj_csv, stringsAsFactors = FALSE)
  if (nrow(puj) == 0) return(NULL)
  puj %>%
    mutate(bin = floor(depart_time / bin_seconds) * bin_seconds) %>%
    group_by(bin) %>%
    summarise(
      puj_count = n(),
      stop_duration = sum(total_stop_duration, na.rm = TRUE),
      planned_stop_duration = sum(total_stop_duration, na.rm = TRUE),
      .groups = "drop"
    ) %>%
    rename(interval_start_s = bin)
}

process_single_run <- function(detector_csv, puj_csv, bin_seconds = 900) {
  if (!file.exists(detector_csv)) return(NULL)
  output <- read.csv(detector_csv, stringsAsFactors = FALSE)
  occ_col <- grep("e1_occupancy|occupancy", colnames(output), value = TRUE)[1]
  if (is.na(occ_col) || !"interval_start_s" %in% colnames(output)) return(NULL)
  output <- output %>%
    mutate(interval_start_s = floor(interval_start_s / bin_seconds) * bin_seconds) %>%
    group_by(interval_start_s) %>%
    summarise(occupancy = mean(.data[[occ_col]], na.rm = TRUE), .groups = "drop")
  puj_df <- aggregate_puj(puj_csv, bin_seconds)
  if (is.null(puj_df)) return(NULL)
  output %>%
    left_join(puj_df %>% select(interval_start_s, puj_count, stop_duration),
              by = "interval_start_s") %>%
    mutate(
      puj_count = ifelse(is.na(puj_count), 0, puj_count),
      stop_duration = ifelse(is.na(stop_duration), 0, stop_duration)
    )
}

process_single_run_full <- function(detector_csv, puj_csv, bin_seconds = 900) {
  if (!file.exists(detector_csv)) return(NULL)
  output <- read.csv(detector_csv, stringsAsFactors = FALSE)
  flow_col <- grep("e1_flow|flow", colnames(output), value = TRUE)[1]
  speed_col <- grep("e1_speed|speed", colnames(output), value = TRUE)[1]
  occ_col <- grep("e1_occupancy|occupancy", colnames(output), value = TRUE)[1]
  if (is.na(occ_col)) return(NULL)
  keep_cols <- c("interval_start_s", flow_col, speed_col, occ_col)
  keep_cols <- unique(keep_cols[!is.na(keep_cols)])
  if (length(keep_cols) < 2) return(NULL)
  output <- output[, keep_cols, drop = FALSE]
  # normalise the occupancy column name so the DAG section can find it
  if (occ_col != "e1_occupancy_pct") {
    colnames(output)[colnames(output) == occ_col] <- "e1_occupancy_pct"
  }
  if (!is.na(flow_col) && flow_col != "e1_flow") {
    colnames(output)[colnames(output) == flow_col] <- "e1_flow"
  }
  if (!is.na(speed_col) && speed_col != "e1_speed") {
    colnames(output)[colnames(output) == speed_col] <- "e1_speed"
  }
  output <- output %>%
    mutate(interval_start_s = floor(interval_start_s / bin_seconds) * bin_seconds) %>%
    group_by(interval_start_s) %>%
    summarise(across(where(is.numeric), ~ mean(.x, na.rm = TRUE)), .groups = "drop")
  puj_df <- aggregate_puj(puj_csv, bin_seconds)
  if (is.null(puj_df)) return(NULL)
  output %>%
    left_join(puj_df %>% select(interval_start_s, puj_count, planned_stop_duration),
              by = "interval_start_s") %>%
    mutate(
      puj_count = ifelse(is.na(puj_count), 0, puj_count),
      planned_stop_duration = ifelse(is.na(planned_stop_duration), 0, planned_stop_duration)
    )
}

# ------------------------------------------------------------------------
# 3. Aggregate all data from all scenarios and runs (via manifest)
# ------------------------------------------------------------------------
cached_file <- file.path(out_dir, "combined_raw_data.rds")
if (file.exists(cached_file)) {
  cat("\n===== Loading previously aggregated data =====\n")
  all_data <- readRDS(cached_file)
} else {
  cat("\n===== Aggregating data from manifest =====\n")
  all_data <- data.frame()
  for (i in seq_len(nrow(manifest))) {
    tmp <- process_single_run(manifest$detector_csv[i], manifest$puj_csv[i], bin_seconds = 900)
    if (!is.null(tmp)) {
      tmp$scenario <- manifest$scenario[i]
      tmp$run <- manifest$run[i]
      all_data <- bind_rows(all_data, tmp)
    }
  }
  saveRDS(all_data, cached_file)
}
all_data <- all_data %>% filter(!is.na(occupancy))
cat(sprintf("\nTotal intervals: %d\n", nrow(all_data)))
cat("Distribution by scenario:\n")
print(table(all_data$scenario))

# Add hour variable
all_data <- all_data %>% mutate(hour = (interval_start_s / 3600) %% 24)

# ------------------------------------------------------------------------
# 4. Exploratory Data Analysis - saved as separate PNG files
# ------------------------------------------------------------------------
# 4.1 Histograms
p_occ <- ggplot(all_data, aes(x = occupancy)) +
  geom_histogram(bins = 40, fill = "steelblue", alpha = 0.7) +
  labs(title = "Distribution of Occupancy", x = "Occupancy (%)", y = "Frequency") +
  theme_minimal()
ggsave(file.path(out_dir, "01_occupancy_distribution.png"), p_occ, width = 8, height = 6)

p_puj <- ggplot(all_data, aes(x = puj_count)) +
  geom_histogram(bins = 30, fill = "darkgreen", alpha = 0.7) +
  labs(title = "Distribution of PUJ Count (per 15 min)", x = "Number of PUJs", y = "Frequency") +
  theme_minimal()
ggsave(file.path(out_dir, "02_puj_distribution.png"), p_puj, width = 8, height = 6)

p_stop <- ggplot(all_data, aes(x = stop_duration)) +
  geom_histogram(bins = 30, fill = "orange", alpha = 0.7) +
  labs(title = "Distribution of Total Stop Duration", x = "Stop Duration (seconds)", y = "Frequency") +
  theme_minimal()
ggsave(file.path(out_dir, "03_stop_duration_distribution.png"), p_stop, width = 8, height = 6)

# 4.2 Scatter plot
p_scatter <- ggplot(all_data, aes(x = puj_count, y = occupancy)) +
  geom_point(alpha = 0.2, size = 1) +
  geom_smooth(method = "loess", se = TRUE, color = "red") +
  labs(title = "PUJ Count vs Occupancy", x = "PUJ Count", y = "Occupancy (%)") +
  theme_minimal()
ggsave(file.path(out_dir, "04_puj_vs_occupancy_scatter.png"), p_scatter, width = 8, height = 6)

# 4.3 Boxplot by high/low PUJ group
high_thresh <- 50
all_data <- all_data %>% mutate(puj_group = ifelse(puj_count > high_thresh, "High PUJ", "Low/Medium PUJ"))
p_box <- ggplot(all_data, aes(x = puj_group, y = occupancy, fill = puj_group)) +
  geom_boxplot() + labs(title = "Occupancy by PUJ Group", x = "", y = "Occupancy (%)") +
  theme_minimal() + theme(legend.position = "none")
ggsave(file.path(out_dir, "05_puj_group_boxplot.png"), p_box, width = 6, height = 6)

# 4.4 Time trends
hourly <- all_data %>% group_by(hour) %>% summarise(avg_occ = mean(occupancy), avg_puj = mean(puj_count), .groups = "drop")
p_time_occ <- ggplot(hourly, aes(x = hour, y = avg_occ)) + geom_line(color = "blue", linewidth = 1) +
  geom_point(size = 2) + labs(title = "Average Occupancy by Hour", x = "Hour", y = "Occupancy (%)") +
  theme_minimal()
p_time_puj <- ggplot(hourly, aes(x = hour, y = avg_puj)) + geom_line(color = "darkgreen", linewidth = 1) +
  geom_point(size = 2) + labs(title = "Average PUJ Count by Hour", x = "Hour", y = "PUJ Count") +
  theme_minimal()
ggsave(file.path(out_dir, "06_time_trend_occupancy.png"), p_time_occ, width = 8, height = 5)
ggsave(file.path(out_dir, "07_time_trend_puj.png"), p_time_puj, width = 8, height = 5)

# 4.5 Correlation between PUJ count and stop duration
p_cor <- ggplot(all_data, aes(x = puj_count, y = stop_duration)) +
  geom_point(alpha = 0.2, size = 1) + geom_smooth(method = "lm", color = "red") +
  labs(title = "PUJ Count vs Stop Duration", x = "PUJ Count", y = "Stop Duration (s)") +
  theme_minimal()
ggsave(file.path(out_dir, "08_puj_stop_correlation.png"), p_cor, width = 8, height = 6)

# 4.6 PUJ distribution by scenario
p_scen <- ggplot(all_data, aes(x = puj_count, fill = scenario)) +
  geom_histogram(bins = 20, alpha = 0.5, position = "identity") +
  labs(title = "PUJ Count Distribution by Scenario", x = "PUJ Count", y = "Frequency") +
  theme_minimal() + theme(legend.position = "bottom")
ggsave(file.path(out_dir, "09_puj_by_scenario.png"), p_scen, width = 10, height = 6)

# ------------------------------------------------------------------------
# 5. Scenario-specific DAGs (Gaussian Bayesian Networks, continuous variables)
# ------------------------------------------------------------------------
scenario_data_full <- list()
for (scen in unique(manifest$scenario)) {
  rows <- manifest[manifest$scenario == scen, , drop = FALSE]
  combined <- data.frame()
  for (i in seq_len(nrow(rows))) {
    tmp <- process_single_run_full(rows$detector_csv[i], rows$puj_csv[i], bin_seconds = 900)
    if (!is.null(tmp)) {
      tmp$scenario <- scen
      combined <- bind_rows(combined, tmp)
    }
  }
  scenario_data_full[[scen]] <- combined
  cat(sprintf("Scenario %s: %d intervals\n", scen, nrow(combined)))
}

for (scen in names(scenario_data_full)) {
  df <- scenario_data_full[[scen]]
  if (is.null(df) || nrow(df) == 0) next
  vars <- df %>%
    select(puj_count, planned_stop_duration,
           any_of(c("e1_flow", "e1_speed", "e1_occupancy_pct"))) %>%
    na.omit()
  vars <- vars %>% mutate(across(everything(), as.numeric))
  # bnlearn::hc needs >=2 variables with non-zero variance
  vars <- vars[, sapply(vars, function(x) length(unique(x)) > 1), drop = FALSE]
  if (ncol(vars) < 3) {
    cat("Skipping", scen, "insufficient variables\n")
    next
  }
  occ_name <- intersect(c("e1_occupancy_pct", "occupancy"), colnames(vars))[1]
  if (is.na(occ_name)) next
  wl <- matrix(c(
    "puj_count", occ_name,
    "planned_stop_duration", occ_name
  ), ncol = 2, byrow = TRUE)
  colnames(wl) <- c("from", "to")
  bl <- matrix(c(
    occ_name, "puj_count",
    occ_name, "planned_stop_duration"
  ), ncol = 2, byrow = TRUE)
  colnames(bl) <- c("from", "to")
  set.seed(2026)
  dag <- tryCatch(hc(vars, whitelist = wl, blacklist = bl), error = function(e) NULL)
  if (is.null(dag)) { cat("DAG learn failed for", scen, "\n"); next }
  png(filename = file.path(out_dir, paste0("DAG_", scen, ".png")),
      width = 800, height = 600, res = 100)
  plot(dag, main = paste("Expert-Guided Causal DAG -", scen))
  dev.off()
  cat("Saved DAG for", scen, "\n")
}

# ------------------------------------------------------------------------
# 6. Global Bayesian Network (discretised, bootstrap averaging) - inference
# ------------------------------------------------------------------------
occ_col_global <- grep("e1_occupancy|occupancy", colnames(all_data), value = TRUE)[1]

# unique() guards against "breaks are not unique" when a variable has many ties (e.g. many zero stops)
.qbreaks <- function(x) unique(quantile(x, probs = c(0, 1/3, 2/3, 1), na.rm = TRUE))
.cut3 <- function(x) {
  br <- .qbreaks(x)
  if (length(br) < 3) return(factor(rep("medium", length(x)), levels = c("low", "medium", "high")))
  labs <- c("low", "medium", "high")[seq_len(length(br) - 1)]
  cut(x, breaks = br, include.lowest = TRUE, labels = labs)
}

bn_data <- all_data %>%
  select(scenario, puj_count, stop_duration, all_of(occ_col_global)) %>%
  filter(!is.na(.data[[occ_col_global]])) %>%
  mutate(
    scenario = as.factor(scenario),
    puj_cat = .cut3(puj_count),
    stop_cat = .cut3(stop_duration),
    occ_cat = .cut3(.data[[occ_col_global]])
  ) %>%
  select(scenario, puj_cat, stop_cat, occ_cat) %>% na.omit() %>%
  mutate(across(c(puj_cat, stop_cat, occ_cat), ~ factor(.x, levels = c("low", "medium", "high"))))

whitelist_global <- matrix(c(
  "scenario", "occ_cat",
  "puj_cat", "occ_cat",
  "stop_cat", "occ_cat"
), ncol = 2, byrow = TRUE)
colnames(whitelist_global) <- c("from", "to")
blacklist_global <- matrix(c(
  "occ_cat", "puj_cat",
  "occ_cat", "stop_cat",
  "occ_cat", "scenario"
), ncol = 2, byrow = TRUE)
colnames(blacklist_global) <- c("from", "to")

set.seed(2026)
boot_res <- boot.strength(bn_data, R = 200, algorithm = "hc",
                          algorithm.args = list(whitelist = whitelist_global, blacklist = blacklist_global),
                          cpdag = FALSE)
avg_dag <- averaged.network(boot_res, threshold = 0.85)
fitted_bn <- bn.fit(avg_dag, data = bn_data, method = "mle")

# Safe query function
query_safe <- function(fitted, evidence_list, event_var, event_value, n = 1e5) {
  tryCatch({
    if (length(evidence_list) == 0) {
      smp <- rbn(fitted, n = n)
      mean(smp[[event_var]] == event_value, na.rm = TRUE)
    } else {
      smp <- cpdist(fitted, nodes = event_var, evidence = evidence_list,
                    method = "lw", n = n)
      mean(smp[[event_var]] == event_value, na.rm = TRUE)
    }
  }, error = function(e) { NA_real_ })
}

# Compute results
marginal <- query_safe(fitted_bn, list(), "occ_cat", "high", n = 1e5)
prob_high <- query_safe(fitted_bn, list(puj_cat = "high", stop_cat = "high"), "occ_cat", "high", n = 1e5)
prob_low <- query_safe(fitted_bn, list(puj_cat = "low", stop_cat = "low"), "occ_cat", "high", n = 1e5)

# Scenario marginal
scen_marginal <- data.frame()
for (s in levels(bn_data$scenario)) {
  p <- query_safe(fitted_bn, list(scenario = s), "occ_cat", "high", n = 5e4)
  scen_marginal <- rbind(scen_marginal, data.frame(scenario = s, prob = p))
}

# PUJ causal effect
puj_eff <- data.frame()
for (lev in c("low", "medium", "high")) {
  p <- query_safe(fitted_bn, list(puj_cat = lev), "occ_cat", "high", n = 5e4)
  puj_eff <- rbind(puj_eff, data.frame(puj_level = lev, prob = p))
}

# Stop causal effect
stop_eff <- data.frame()
for (lev in c("low", "medium", "high")) {
  p <- query_safe(fitted_bn, list(stop_cat = lev), "occ_cat", "high", n = 5e4)
  stop_eff <- rbind(stop_eff, data.frame(stop_level = lev, prob = p))
}

# Interaction (low/high only)
interaction_df <- expand.grid(scenario = levels(bn_data$scenario),
                              puj = c("low", "high"),
                              stop = c("low", "high"),
                              stringsAsFactors = FALSE)
interaction_df$prob <- NA
for (i in 1:nrow(interaction_df)) {
  interaction_df$prob[i] <- query_safe(
    fitted_bn,
    list(scenario = interaction_df$scenario[i],
         puj_cat = interaction_df$puj[i],
         stop_cat = interaction_df$stop[i]),
    "occ_cat", "high", n = 3e4
  )
}

# Plot and save results
p_marginal <- ggplot(scen_marginal, aes(x = scenario, y = prob, fill = scenario)) +
  geom_col() + geom_text(aes(label = sprintf("%.3f", prob)), vjust = -0.3) +
  labs(title = "Marginal Congestion Probability by Scenario", y = "P(High Occupancy)") +
  theme_minimal() + theme(axis.text.x = element_text(angle = 45, hjust = 1), legend.position = "none")
ggsave(file.path(out_dir, "10_marginal_prob_by_scenario.png"), p_marginal, width = 8, height = 6)

p_puj_eff <- ggplot(puj_eff, aes(x = puj_level, y = prob, fill = puj_level)) +
  geom_col() + geom_text(aes(label = sprintf("%.3f", prob)), vjust = -0.3) +
  labs(title = "Causal Effect of PUJ Count on Congestion", x = "PUJ Count Level", y = "P(High Occupancy)") +
  theme_minimal() + theme(legend.position = "none")
ggsave(file.path(out_dir, "11_puj_causal_effect.png"), p_puj_eff, width = 6, height = 6)

p_stop_eff <- ggplot(stop_eff, aes(x = stop_level, y = prob, fill = stop_level)) +
  geom_col() + geom_text(aes(label = sprintf("%.3f", prob)), vjust = -0.3) +
  labs(title = "Causal Effect of Stop Duration on Congestion", x = "Stop Duration Level", y = "P(High Occupancy)") +
  theme_minimal() + theme(legend.position = "none")
ggsave(file.path(out_dir, "12_stop_causal_effect.png"), p_stop_eff, width = 6, height = 6)

p_inter <- ggplot(interaction_df, aes(x = puj, y = stop, fill = prob)) +
  geom_tile() + geom_text(aes(label = sprintf("%.3f", prob)), size = 3) +
  facet_wrap(~scenario, ncol = 2) +
  scale_fill_gradient(low = "white", high = "red", limits = c(0,1)) +
  labs(title = "Interaction: Scenario x PUJ x Stop", x = "PUJ Count", y = "Stop Duration") +
  theme_minimal()
ggsave(file.path(out_dir, "13_interaction_heatmap.png"), p_inter, width = 10, height = 8)

# Save tables
write.csv(scen_marginal, file.path(out_dir, "scenario_marginal.csv"), row.names = FALSE)
write.csv(puj_eff, file.path(out_dir, "puj_causal_effect.csv"), row.names = FALSE)
write.csv(stop_eff, file.path(out_dir, "stop_causal_effect.csv"), row.names = FALSE)
write.csv(interaction_df, file.path(out_dir, "interaction_table.csv"), row.names = FALSE)

# DAG edges from global BN
dag_edges <- data.frame(
  from = arcs(avg_dag)[,1],
  to = arcs(avg_dag)[,2],
  strength = boot_res[match(paste(arcs(avg_dag)[,1], arcs(avg_dag)[,2]),
                            paste(boot_res$from, boot_res$to)), "strength"]
)
write.csv(dag_edges, file.path(out_dir, "global_dag_edges.csv"), row.names = FALSE)

cat("\n===== RESULTS SUMMARY =====\n")
cat("Marginal congestion probability:", round(marginal, 4), "\n")
cat("High interference (PUJ high & stop high):", round(prob_high, 4), "\n")
cat("Low interference (PUJ low & stop low):", round(prob_low, 4), "\n")
if (!is.na(prob_low) && prob_low > 0)
  cat("Risk ratio:", round(prob_high / prob_low, 2), "\n")

cat("\n===== All outputs saved to:", out_dir, "=====\n")
