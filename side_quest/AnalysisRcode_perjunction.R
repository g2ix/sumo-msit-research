# ========================================================================
# PER-JUNCTION variant of the Bayesian-network analysis.
#
# Difference vs AnalysisRcode_adapted.R:
#   - Occupancy is NOT the network-wide E1 mean. Instead, congestion is measured
#     per CONTROLLED JUNCTION using that junction's E2 lane-area (queue) detectors
#     (mean e2_occupancy_pct over the junction's E2 detectors per 15-min bin).
#   - "junction" becomes an explicit node/parent of occupancy in the BN.
#   - Outputs per-junction marginals, PUJ/stop causal effects, and a global DAG
#     that includes the junction node.
#
# The 4 controlled junctions come from config signal_control.detector_groups:
#   Bottleneck / Cabangcalan / Talamban, USC Gate 1, USC Gate 2, USC Gate 3.
#
# Isolation: reads only side_quest/r_staging + recorded paths; writes only under
# side_quest/r_staging/analysis_results_perjunction. Original scripts untouched.
#
# Prereq:  python scripts/exploratory/stage_for_r_analysis.py --all-runs
# Run:     Rscript side_quest/AnalysisRcode_perjunction.R
# ========================================================================

if (nzchar(Sys.getenv("R_LIBS_USER"))) .libPaths(c(Sys.getenv("R_LIBS_USER"), .libPaths()))
library(dplyr)
library(ggplot2)
library(bnlearn)

staging_root <- "D:/sumo-msit-research/side_quest/r_staging"
manifest_path <- file.path(staging_root, "manifest.csv")
if (!file.exists(manifest_path)) {
  stop(paste0("manifest.csv not found at ", manifest_path,
              "\nRun first:  python scripts/exploratory/stage_for_r_analysis.py --all-runs"))
}
manifest <- read.csv(manifest_path, stringsAsFactors = FALSE)
out_dir <- file.path(staging_root, "analysis_results_perjunction")
if (!dir.exists(out_dir)) dir.create(out_dir, recursive = TRUE)

sanitize <- function(s) gsub("[^A-Za-z0-9]+", "_", s)

# ------------------------------------------------------------------------
# 1. Build long per-(scenario, run, junction, 15-min bin) dataset
#    occupancy_e2 = mean e2_occupancy_pct over that junction's E2 detectors
#    puj_count / stop_duration = network PUV departures in the bin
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

process_run_perjunction <- function(detector_csv, puj_csv, bin_seconds = 900) {
  if (!file.exists(detector_csv)) return(NULL)
  d <- read.csv(detector_csv, stringsAsFactors = FALSE)
  e2 <- d %>% filter(detector_class == "e2_lane_area", junction_id != "UNMAPPED")
  if (nrow(e2) == 0) return(NULL)
  occ_by_jb <- e2 %>%
    mutate(interval_start_s = floor(interval_start_s / bin_seconds) * bin_seconds) %>%
    group_by(junction_label, interval_start_s) %>%
    summarise(occupancy = mean(e2_occupancy_pct, na.rm = TRUE), .groups = "drop") %>%
    filter(!is.nan(occupancy), !is.na(occupancy))
  puj_df <- aggregate_puj(puj_csv, bin_seconds)
  if (is.null(puj_df)) return(NULL)
  occ_by_jb %>%
    left_join(puj_df, by = "interval_start_s") %>%
    mutate(puj_count = ifelse(is.na(puj_count), 0, puj_count),
           stop_duration = ifelse(is.na(stop_duration), 0, stop_duration))
}

all_data <- data.frame()
for (i in seq_len(nrow(manifest))) {
  tmp <- process_run_perjunction(manifest$detector_csv[i], manifest$puj_csv[i], 900)
  if (!is.null(tmp) && nrow(tmp) > 0) {
    tmp$scenario <- manifest$scenario[i]
    tmp$run <- manifest$run[i]
    all_data <- bind_rows(all_data, tmp)
  }
}
all_data <- all_data %>% filter(!is.na(occupancy))
cat(sprintf("\nTotal (junction x 15-min) rows: %d\n", nrow(all_data)))
cat("Rows per junction:\n"); print(table(all_data$junction_label))
cat("Rows per scenario:\n"); print(table(all_data$scenario))
write.csv(all_data, file.path(out_dir, "perjunction_raw_data.csv"), row.names = FALSE)

# ------------------------------------------------------------------------
# 2. EDA (faceted by junction)
# ------------------------------------------------------------------------
p_occ <- ggplot(all_data, aes(x = occupancy)) +
  geom_histogram(bins = 40, fill = "steelblue", alpha = 0.7) +
  facet_wrap(~junction_label, scales = "free_y") +
  labs(title = "E2 Occupancy distribution by junction", x = "E2 occupancy (%)", y = "Freq") +
  theme_minimal()
ggsave(file.path(out_dir, "PJ_01_occupancy_by_junction.png"), p_occ, width = 10, height = 7)

p_sc <- ggplot(all_data, aes(x = puj_count, y = occupancy)) +
  geom_point(alpha = 0.25, size = 1) + geom_smooth(method = "loess", se = TRUE, color = "red") +
  facet_wrap(~junction_label, scales = "free") +
  labs(title = "PUJ count vs E2 occupancy by junction", x = "PUJ count (per 15 min)", y = "E2 occupancy (%)") +
  theme_minimal()
ggsave(file.path(out_dir, "PJ_02_puj_vs_occupancy_by_junction.png"), p_sc, width = 10, height = 7)

p_box <- ggplot(all_data, aes(x = junction_label, y = occupancy, fill = junction_label)) +
  geom_boxplot() +
  labs(title = "E2 occupancy by junction", x = "", y = "E2 occupancy (%)") +
  theme_minimal() + theme(legend.position = "none", axis.text.x = element_text(angle = 20, hjust = 1))
ggsave(file.path(out_dir, "PJ_03_occupancy_boxplot.png"), p_box, width = 9, height = 6)

# ------------------------------------------------------------------------
# 3. Global discretised BN including the junction node
# ------------------------------------------------------------------------
.qbreaks <- function(x) unique(quantile(x, probs = c(0, 1/3, 2/3, 1), na.rm = TRUE))
.cut3 <- function(x) {
  br <- .qbreaks(x)
  if (length(br) < 3) return(factor(rep("medium", length(x)), levels = c("low", "medium", "high")))
  labs <- c("low", "medium", "high")[seq_len(length(br) - 1)]
  factor(cut(x, breaks = br, include.lowest = TRUE, labels = labs), levels = c("low", "medium", "high"))
}

bn_data <- all_data %>%
  mutate(
    scenario = as.factor(scenario),
    junction = as.factor(junction_label),
    puj_cat = .cut3(puj_count),
    stop_cat = .cut3(stop_duration),
    occ_cat = .cut3(occupancy)
  ) %>%
  select(scenario, junction, puj_cat, stop_cat, occ_cat) %>%
  na.omit()

cat(sprintf("\nBN rows: %d\n", nrow(bn_data)))

# Exogenous design vars (scenario, junction) are roots: block edges INTO them.
levels_occ_parents <- c("scenario", "junction", "puj_cat", "stop_cat")
whitelist_global <- do.call(rbind, lapply(levels_occ_parents, function(v) c(v, "occ_cat")))
colnames(whitelist_global) <- c("from", "to")
bl <- list()
for (v in c("scenario", "junction")) {
  for (u in c("occ_cat", "puj_cat", "stop_cat", "scenario", "junction")) {
    if (u != v) bl[[length(bl) + 1]] <- c(u, v)
  }
}
bl[[length(bl) + 1]] <- c("occ_cat", "puj_cat")
bl[[length(bl) + 1]] <- c("occ_cat", "stop_cat")
blacklist_global <- do.call(rbind, bl)
colnames(blacklist_global) <- c("from", "to")

set.seed(2026)
boot_res <- boot.strength(bn_data, R = 200, algorithm = "hc",
                          algorithm.args = list(whitelist = whitelist_global,
                                                blacklist = blacklist_global),
                          cpdag = FALSE)
avg_dag <- averaged.network(boot_res, threshold = 0.85)
fitted_bn <- bn.fit(avg_dag, data = bn_data, method = "mle")

png(file.path(out_dir, "PJ_DAG_global.png"), width = 900, height = 650, res = 100)
plot(avg_dag, main = "Per-Junction Global Bayesian Network")
dev.off()

dag_edges <- data.frame(
  from = arcs(avg_dag)[, 1], to = arcs(avg_dag)[, 2],
  strength = boot_res[match(paste(arcs(avg_dag)[, 1], arcs(avg_dag)[, 2]),
                            paste(boot_res$from, boot_res$to)), "strength"]
)
write.csv(dag_edges, file.path(out_dir, "perjunction_global_dag_edges.csv"), row.names = FALSE)

# ------------------------------------------------------------------------
# 4. Inference: per-junction marginals + causal effects
# ------------------------------------------------------------------------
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

junc_levels <- levels(bn_data$junction)

# Marginal P(High E2 occupancy) per junction
jm <- data.frame()
for (j in junc_levels) {
  p <- query_safe(fitted_bn, list(junction = j), "occ_cat", "high")
  jm <- rbind(jm, data.frame(junction = j, prob_high_occ = p))
}
write.csv(jm, file.path(out_dir, "perjunction_marginal.csv"), row.names = FALSE)

# PUJ causal effect on high occupancy, per junction
je <- expand.grid(junction = junc_levels, puj = c("low", "medium", "high"),
                  stringsAsFactors = FALSE)
je$prob_high_occ <- NA
for (i in seq_len(nrow(je))) {
  je$prob_high_occ[i] <- query_safe(
    fitted_bn, list(junction = je$junction[i], puj_cat = je$puj[i]), "occ_cat", "high")
}
write.csv(je, file.path(out_dir, "perjunction_puj_effect.csv"), row.names = FALSE)

# Stop-dwell causal effect on high occupancy, per junction
se <- expand.grid(junction = junc_levels, stop = c("low", "medium", "high"),
                  stringsAsFactors = FALSE)
se$prob_high_occ <- NA
for (i in seq_len(nrow(se))) {
  se$prob_high_occ[i] <- query_safe(
    fitted_bn, list(junction = se$junction[i], stop_cat = se$stop[i]), "occ_cat", "high")
}
write.csv(se, file.path(out_dir, "perjunction_stop_effect.csv"), row.names = FALSE)

# Plots
p_jm <- ggplot(jm, aes(x = reorder(junction, prob_high_occ), y = prob_high_occ, fill = junction)) +
  geom_col() + geom_text(aes(label = sprintf("%.2f", prob_high_occ)), hjust = -0.1) +
  coord_flip() + ylim(0, 1) +
  labs(title = "Marginal P(High E2 occupancy) by junction", x = "", y = "P(High)") +
  theme_minimal() + theme(legend.position = "none")
ggsave(file.path(out_dir, "PJ_10_marginal_by_junction.png"), p_jm, width = 9, height = 5)

p_je <- ggplot(je, aes(x = factor(puj, levels = c("low", "medium", "high")),
                       y = prob_high_occ, fill = puj)) +
  geom_col() + facet_wrap(~junction) + ylim(0, 1) +
  geom_text(aes(label = sprintf("%.2f", prob_high_occ)), vjust = -0.3, size = 3) +
  labs(title = "PUJ count effect on P(High E2 occupancy) by junction",
       x = "PUJ count level", y = "P(High)") +
  theme_minimal() + theme(legend.position = "none")
ggsave(file.path(out_dir, "PJ_11_puj_effect_by_junction.png"), p_je, width = 10, height = 7)

p_se <- ggplot(se, aes(x = factor(stop, levels = c("low", "medium", "high")),
                       y = prob_high_occ, fill = stop)) +
  geom_col() + facet_wrap(~junction) + ylim(0, 1) +
  geom_text(aes(label = sprintf("%.2f", prob_high_occ)), vjust = -0.3, size = 3) +
  labs(title = "Stop-dwell effect on P(High E2 occupancy) by junction",
       x = "Stop duration level", y = "P(High)") +
  theme_minimal() + theme(legend.position = "none")
ggsave(file.path(out_dir, "PJ_12_stop_effect_by_junction.png"), p_se, width = 10, height = 7)

cat("\n===== PER-JUNCTION RESULTS =====\n")
cat("Marginal P(High E2 occupancy) by junction:\n"); print(jm)
cat("\nGlobal DAG edges:\n"); print(dag_edges)
cat("\n===== Outputs saved to:", out_dir, "=====\n")
