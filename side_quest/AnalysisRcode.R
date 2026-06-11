# ========================================================================
# Analysis: Digital Twin + Bayesian Network for PUJ and Congestion
# This script  includes:
#   1. Data aggregation from multiple scenarios and runs
#   2. Exploratory data analysis (distributions, time trends, correlations)
#   3. Scenario-specific DAGs (Gaussian Bayesian networks with expert constraints)
#   4. Global Bayesian network (discretised, bootstrap averaging) for comparison
#   5. Probabilistic inference (marginal, causal effects, interactions)
#   6. All outputs saved as PNG images + CSV tables.
# ========================================================================

# ------------------------------------------------------------------------
# 0. Load required packages
# ------------------------------------------------------------------------
# install.packages(c("xml2", "dplyr", "tidyr", "ggplot2", "patchwork", "bnlearn", "Rgraphviz"))
# Note: Rgraphviz is optional for nicer DAG plots; if not available, use base plot.

library(xml2)      # Read XML route files
library(dplyr)     # Data manipulation
library(tidyr)     # Reshaping data
library(ggplot2)   # Advanced plotting
library(patchwork) # Combine multiple plots (for some multi-panel figures)
library(bnlearn)   # Bayesian network learning and inference

# ------------------------------------------------------------------------
# 1. Set paths and create folder mapping
# ------------------------------------------------------------------------
main_path <- "D:/MC_AIDS/2026/外籍生專題/Gran/Data_Generated" #Needs to be changed to the analysis data folder
top_folders <- list.dirs(main_path, recursive = FALSE, full.names = FALSE)

folder_mapping <- list()
for (folder in top_folders) {
  simplified_name <- sub("^[0-9]+_", "", folder)
  folder_mapping[[folder]] <- simplified_name
}

cat("\n===== Folder name mapping =====\n")
for (orig in names(folder_mapping)) {
  cat(orig, " -> ", folder_mapping[[orig]], "\n")
}

# Create output directory for images and tables
out_dir <- file.path(main_path, "analysis_results_v2")
if (!dir.exists(out_dir)) dir.create(out_dir, recursive = TRUE)

# ------------------------------------------------------------------------
# 2. Helper functions to extract PUJ data from XML and merge with detector CSV
# ------------------------------------------------------------------------
extract_puj_stops <- function(xml_path) {
  route_xml <- read_xml(xml_path)
  vehicles <- xml_find_all(route_xml, ".//vehicle[stop]")
  if (length(vehicles) == 0) return(NULL)
  df <- data.frame()
  for (v in vehicles) {
    v_id <- xml_attr(v, "id")
    depart <- as.numeric(xml_attr(v, "depart"))
    stops <- xml_find_all(v, "./stop")
    durations <- as.numeric(xml_attr(stops, "duration"))
    total_dur <- sum(durations, na.rm = TRUE)
    df <- rbind(df, data.frame(
      vehicle_id = v_id,
      depart_time = depart,
      total_stop_duration = total_dur
    ))
  }
  return(df)
}

process_single_run <- function(scenario_path, run_name, bin_seconds = 900) {
  xml_file <- file.path(scenario_path, paste0(run_name, ".rou.xml"))
  if (!file.exists(xml_file)) return(NULL)
  csv_files <- list.files(file.path(scenario_path, run_name),
                          pattern = "detector.*\\.csv$", full.names = TRUE)
  if (length(csv_files) == 0) return(NULL)
  output <- read.csv(csv_files[1], stringsAsFactors = FALSE)
  occ_col <- grep("e1_occupancy|occupancy", colnames(output), value = TRUE)[1]
  if (is.na(occ_col)) return(NULL)
  if (!"interval_start_s" %in% colnames(output)) {
    time_col <- grep("time|interval", colnames(output), value = TRUE)[1]
    if (is.na(time_col)) return(NULL)
    colnames(output)[colnames(output) == time_col] <- "interval_start_s"
  }
  output <- output %>%
    mutate(interval_start_s = floor(interval_start_s / bin_seconds) * bin_seconds) %>%
    group_by(interval_start_s) %>%
    summarise(occupancy = mean(.data[[occ_col]], na.rm = TRUE), .groups = "drop")
  puj_df <- extract_puj_stops(xml_file)
  if (is.null(puj_df)) return(NULL)
  puj_df <- puj_df %>%
    mutate(bin = floor(depart_time / bin_seconds) * bin_seconds) %>%
    group_by(bin) %>%
    summarise(puj_count = n(), stop_duration = sum(total_stop_duration), .groups = "drop") %>%
    rename(interval_start_s = bin)
  merged <- output %>%
    left_join(puj_df, by = "interval_start_s") %>%
    mutate(
      puj_count = ifelse(is.na(puj_count), 0, puj_count),
      stop_duration = ifelse(is.na(stop_duration), 0, stop_duration)
    )
  return(merged)
}

# ------------------------------------------------------------------------
# 3. Aggregate all data from all scenarios and runs
# ------------------------------------------------------------------------
cached_file <- file.path(out_dir, "combined_raw_data.rds")
if (file.exists(cached_file)) {
  cat("\n===== Loading previously aggregated data =====\n")
  all_data <- readRDS(cached_file)
} else {
  cat("\n===== Aggregating data from all scenarios (this may take a few minutes) =====\n")
  all_data <- data.frame()
  for (orig in top_folders) {
    scen_path <- file.path(main_path, orig)
    scen_name <- folder_mapping[[orig]]
    runs <- list.dirs(scen_path, recursive = FALSE, full.names = FALSE)
    for (run in runs) {
      tmp <- process_single_run(scen_path, run, bin_seconds = 900)
      if (!is.null(tmp)) {
        tmp$scenario <- scen_name
        tmp$run <- run
        all_data <- bind_rows(all_data, tmp)
      }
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
# 4. Exploratory Data Analysis – saved as separate PNG files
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
#    This replicates the "Expert-Guided Causal DAG" figures from your PDF.
# ------------------------------------------------------------------------
# For each scenario, we need the raw data without discretisation.
# We will extract the required variables: puj_count, planned_stop_duration,
# e1_flow, e1_speed, e1_occupancy_pct (or equivalent).
# Since all_data currently has only occupancy, puj_count, stop_duration,
# we need to go back to the original combined data that includes flow and speed.
# We can either reload the full data from the earlier aggregation (all_data_combined)
# or we can add those columns during aggregation. Let's modify the aggregation step
# to keep flow and speed as well.

# Because our process_single_run only kept occupancy, we need a new aggregation
# that retains e1_flow, e1_speed, e1_occupancy_pct. Let's create a separate function.

process_single_run_full <- function(scenario_path, run_name, bin_seconds = 900) {
  xml_file <- file.path(scenario_path, paste0(run_name, ".rou.xml"))
  if (!file.exists(xml_file)) return(NULL)
  csv_files <- list.files(file.path(scenario_path, run_name),
                          pattern = "detector.*\\.csv$", full.names = TRUE)
  if (length(csv_files) == 0) return(NULL)
  output <- read.csv(csv_files[1], stringsAsFactors = FALSE)
  # Identify columns: e1_flow, e1_speed, e1_occupancy_pct (or similar)
  flow_col <- grep("e1_flow|flow", colnames(output), value = TRUE)[1]
  speed_col <- grep("e1_speed|speed", colnames(output), value = TRUE)[1]
  occ_col <- grep("e1_occupancy|occupancy", colnames(output), value = TRUE)[1]
  if (is.na(occ_col)) return(NULL)
  # Keep only needed columns
  keep_cols <- c("interval_start_s", flow_col, speed_col, occ_col)
  keep_cols <- keep_cols[!is.na(keep_cols)]
  if (length(keep_cols) < 2) return(NULL)
  output <- output[, keep_cols]
  if (!"interval_start_s" %in% colnames(output)) {
    time_col <- grep("time|interval", colnames(output), value = TRUE)[1]
    if (is.na(time_col)) return(NULL)
    colnames(output)[colnames(output) == time_col] <- "interval_start_s"
  }
  # Aggregate to bin_seconds
  output <- output %>%
    mutate(interval_start_s = floor(interval_start_s / bin_seconds) * bin_seconds) %>%
    group_by(interval_start_s) %>%
    summarise(across(where(is.numeric), mean, na.rm = TRUE), .groups = "drop")
  # PUJ data
  puj_df <- extract_puj_stops(xml_file)
  if (is.null(puj_df)) return(NULL)
  puj_df <- puj_df %>%
    mutate(bin = floor(depart_time / bin_seconds) * bin_seconds) %>%
    group_by(bin) %>%
    summarise(
      puj_count = n(),
      planned_stop_duration = sum(total_stop_duration),
      .groups = "drop"
    ) %>%
    rename(interval_start_s = bin)
  merged <- output %>%
    left_join(puj_df, by = "interval_start_s") %>%
    mutate(
      puj_count = ifelse(is.na(puj_count), 0, puj_count),
      planned_stop_duration = ifelse(is.na(planned_stop_duration), 0, planned_stop_duration)
    )
  return(merged)
}

# Aggregate full data for each scenario separately (for DAGs)
scenario_data_full <- list()
for (orig in top_folders) {
  scen_path <- file.path(main_path, orig)
  scen_name <- folder_mapping[[orig]]
  runs <- list.dirs(scen_path, recursive = FALSE, full.names = FALSE)
  combined <- data.frame()
  for (run in runs) {
    tmp <- process_single_run_full(scen_path, run, bin_seconds = 900)
    if (!is.null(tmp)) {
      tmp$scenario <- scen_name
      combined <- bind_rows(combined, tmp)
    }
  }
  scenario_data_full[[scen_name]] <- combined
  cat(sprintf("Scenario %s: %d intervals\n", scen_name, nrow(combined)))
}

# For each scenario, learn a Gaussian BN with whitelist/blacklist and plot DAG
# Whitelist: puj_count -> e1_occupancy_pct, planned_stop_duration -> e1_occupancy_pct
# Blacklist: reverse edges

for (scen in names(scenario_data_full)) {
  df <- scenario_data_full[[scen]]
  if (is.null(df) || nrow(df) == 0) next
  # Select relevant numeric variables, remove NA
  vars <- df %>%
    select(puj_count, planned_stop_duration,
           any_of(c("e1_flow", "e1_speed", "e1_occupancy_pct"))) %>%
    na.omit()
  # Ensure all are numeric
  vars <- vars %>% mutate(across(everything(), as.numeric))
  if (ncol(vars) < 3) {
    cat("Skipping", scen, "insufficient variables\n")
    next
  }
  # Define whitelist and blacklist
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
  # Learn structure using hill-climbing with constraints
  set.seed(2026)
  dag <- hc(vars, whitelist = wl, blacklist = bl)
  # Plot DAG
  png(filename = file.path(out_dir, paste0("DAG_", scen, ".png")),
      width = 800, height = 600, res = 100)
  plot(dag, main = paste("Expert-Guided Causal DAG -", scen))
  dev.off()
  cat("Saved DAG for", scen, "\n")
}

# ------------------------------------------------------------------------
# 6. Global Bayesian Network (discretised, bootstrap averaging) – inference
#    This part generates additional plots (marginal, causal effects, interaction)
# ------------------------------------------------------------------------
# Prepare discretised data
occ_col_global <- grep("e1_occupancy|occupancy", colnames(all_data), value = TRUE)[1]
bn_data <- all_data %>%
  select(scenario, puj_count, stop_duration, all_of(occ_col_global)) %>%
  filter(!is.na(.data[[occ_col_global]])) %>%
  mutate(
    scenario = as.factor(scenario),
    puj_cat = cut(puj_count,
                  breaks = quantile(puj_count, probs = c(0, 1/3, 2/3, 1), na.rm = TRUE),
                  include.lowest = TRUE, labels = c("low", "medium", "high")),
    stop_cat = cut(stop_duration,
                   breaks = quantile(stop_duration, probs = c(0, 1/3, 2/3, 1), na.rm = TRUE),
                   include.lowest = TRUE, labels = c("low", "medium", "high")),
    occ_cat = cut(.data[[occ_col_global]],
                  breaks = quantile(.data[[occ_col_global]], probs = c(0, 1/3, 2/3, 1), na.rm = TRUE),
                  include.lowest = TRUE, labels = c("low", "medium", "high"))
  ) %>%
  select(scenario, puj_cat, stop_cat, occ_cat) %>% na.omit()

# Bootstrap model averaging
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
  labs(title = "Interaction: Scenario × PUJ × Stop", x = "PUJ Count", y = "Stop Duration") +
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