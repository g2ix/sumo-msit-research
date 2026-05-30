


Development of a High-Fidelity SUMO-Based Microsimulation with
IoT-Driven Control and PPO Reinforcement Learning Control for
Heterogeneous Traffic in Data-Scarce Environment: The Banilad–Talamban
## Corridor, Cebu City



## A Thesis Proposal
Presented to the Faculty of the
Department of Computer, Information Sciences, and Mathematics
University of San Carlos
## Cebu City, Philippines



## In Partial Fulfillment
of the requirements for the Degree
## MASTER OF SCIENCE IN INFORMATION TECHNOLOGY



## By
## GRAN G. SABANDAL



ANGIE C. CANILLO, Ph.D.
## Faculty Adviser


## December 15, 2025


## ABSTRACT
This research develops and evaluates a three-algorithm traffic signal control
framework for the congestion-prone Banilad-Talamban corridor of Cebu City,
Philippines, utilizing the Simulation of Urban Mobility (SUMO) platform coupled
with the Python Traffic Control Interface (TraCI). The study models a fully
heterogeneous traffic environment comprising five vehicle classes — private
cars, motorcycles, Public Utility Jeepneys/Buses (PUVs), and bicycles —
parameterized using JICA (2021) Passenger Car Unit equivalents and locally
calibrated kinematic profiles derived from literature and field observation. Three
signal control algorithms are developed and compared: (1) a Fixed-Time
baseline, (2) an IoT-Enabled Actuated Gap-Out controller, and (3) a Proximal
Policy Optimization (PPO) Deep Reinforcement Learning agent trained within a
synthetic SUMO environment using domain randomization. Addressing the
critical constraint of data scarcity, the study employs a multi-method Synthetic
Data Verification protocol comprising five validation approaches: GEH statistics,
Mean Absolute Percentage Error (MAPE), video-based manual count calibration,
statistical analysis across 30 simulation runs per scenario, and face validity visual
audit. Performance is evaluated using five Key Performance Indicators across six
demand scenarios, generating a 540-run statistical dataset that enables
inferential comparison across all three algorithms. This research aims to
contribute a replicable, open-source framework for developing and validating
RL-based signal control in data-scarce heterogeneous traffic environments,
addressing a critical methodological gap in Intelligent Transportation Systems
research for developing-country heterogeneous traffic environments.

Keywords: Traffic Microsimulation, SUMO, PPO Reinforcement Learning,
IoT-Enabled Control, TraCI, Synthetic Data Verification, Heterogeneous Traffic,
Data-Scarce Environments, ITS

iv

## TABLE OF CONTENTS
APPROVAL SHEET  ii
ACKNOWLEDGEMENT  iii
ABSTRACT  iv
TABLE OF CONTENTS  v
LIST OF FIGURES  vii
LIST OF TABLES  viii
## CHAPTER I: INTRODUCTION  1
1.1 Rationale of the Study  1
1.2 Statement of the Problem  2
## 1.2.1 General Objectives  2
## 1.2.2 Research Questions  2
## 1.2.3 Specific Objectives  3
1.3 Significance of the Study  3
1.4 Scope and Limitation  5
## CHAPTER II: REVIEW OF RELATED LITERATURE  6
## CHAPTER III: TECHNICAL BACKGROUND  12
## CHAPTER IV: DESIGN AND METHODOLOGY  16
## 4.1 Methodological Architecture  16
## 4.1.1 Network Engineering  16
## 4.1.2 Modeling Heterogenous Traffic  15
4.1.3 Data Collection: Video-Based Manual Count  19
## 4.1.4 Synthetic Demand Generation  19
## 4.2 Algorithmic Implementation  21
## 4.2.1 System Architecture: Software-in-the-loop  21
4.2.2 Algorithm 1: Baseline Fixed-Time Control  23
4.2.3 Algorithm 2: IoT-Enabled Actuated Control (Gap-Out Logic)  24
v

4.2.4 Algorithm 3: PPO Reinforcement Learning Controller  24
## 4.3 Concepts  25
4.4 Analysis and Design  25
## 4.5 Development Model  26
## 4.6 Development Approach  27
## 4.7 Software Development Tools  27
## 4.8 Project Management  27
4.8.1 Schedule and Timeline  27
## 4.8.2 Responsibilities  29
4.8.3 Budget and Cost Management  29
4.9 Verification and Validation in Data-Scarce Environments  30
4.9.1 Verification and Validation  30
## 4.9.2 Statistical Analysis  32
## BIBLIOGRAPHY  35
## APPENDICES  41
## CURRICULUM VITAE  42

v

## LIST OF TABLES
Table 1. Comparative Analysis of Traffic Simulators for Academic Research 7
Table 2. Proposed Vehicle Parameters for Talamban Simulation 17
Table 3. Scenario Design for Sensitivity Analysis 20
Table 4. Three-Algorithm Comparative Framework 22
## Table 5. Budget Projection 29
## Table 6. Comprehensive Validation Framework   31
Table 7. Key Performance Indicators (KPIs) for Algorithm Evaluation 33
















vii

## LIST OF FIGURES


viii

## CHAPTER I
## INTRODUCTION
This chapter of this research paper focuses on establishing the
understanding of the current situation of the targeted research area. Focuses on
the basis of this research to fill the gaps in scientific knowledge that currently
exist. Highlighting the gaps and to how and why the need to feel the gaps.
1.1 Rationale of the Study
The metropolitan landscape of Cebu City, particularly the northern
Banilad-Talamban corridor, represents a quintessential case study in
developing-world traffic congestion. Unlike the structured grid systems
characteristic of Western urban planning, this corridor functions as a high-friction
arterial road where capacity is routinely exceeded by demand. Reports from the
Japan International Cooperation Agency (JICA) highlighted this corridor as a
critical bottleneck, noting that without significant intervention, volume-to-capacity
ratios will continue to deteriorate, leading to economic losses estimated in the
billions of pesos daily (JICA, 2021).
The complexity of this congestion is defined by its distinctively
heterogeneous composition. The traffic flow is not dominated solely by private
sedans but is characterized by the pervasive presence of Public Utility
Jeepneys/Busses (PUVs), an increasing volume of motorcycles, and a growing
population of bicycle commuters — particularly following post-pandemic active
transport initiatives. The driving behavior associated with these modes—such as
PUVs stopping mid-block to load passengers and motorcycles engaging in
lane-splitting, buses dwelling at informal stops — creates stochastic flow
disruptions that traditional fixed-time signals cannot manage (Shih, 2015; Wang
et al., 2022).
This environment presents an ideal testbed for applying computational
intelligence. Critically, while the Smart City paradigm suggests deploying IoT
## 1

sensors to mitigate these delays, the physical implementation of such hardware
is often cost-prohibitive for academic research (Lopez et al., 2018). Research
from Taiwan's Institute of Transportation has demonstrated that AI reinforcement
learning signal control — specifically DDPG and PPO-based agents — can
achieve significant delay reductions even when trained on simulated
environments and validated in real-world fields (Hwang et al., 2022; 2024; 2025).
These findings establish the feasibility of the current research approach and
provide a methodological precedent directly applicable to the Cebu context.
Furthermore, Hwang et al. (2022) demonstrated that low-resolution sensor
inputs — simple vehicle counts and queue lengths — are sufficient to train
sophisticated RL agents that achieve performance comparable to systems with
high-resolution trajectory data. This finding directly validates the research design
of the current study, where virtual induction loop detectors (SUMO E1 and E2
elements) serve as the sole sensor input, transforming a perceived data
constraint into a deliberate design choice aligned with real-world deployment
feasibility in developing cities.
1.2 Statement of the Problem
## 1.2.1 General Objective
This study develops a high-fidelity microsimulation of the
Banilad-Talamban corridor using SUMO, populated with five
heterogeneous vehicle types (cars, motorcycles, Jeepneys, buses, and
bicycles), and evaluates three signal control algorithms — Fixed-Time,
IoT-Actuated Gap-Out, and PPO Reinforcement Learning — within a
computationally rigorous Synthetic Data Verification framework.
## 1.2.2 Research Questions
This study is guided by the following research questions:
● RQ1: Does an IoT-enabled actuated signal control algorithm
demonstrate measurable improvement in average vehicle delay,
## 2

queue length, and traffic clearance time compared to a fixed-time
baseline under heterogeneous traffic conditions in a synthetic
Banilad-Talamban simulation?
● RQ2: Does a PPO-based deep reinforcement learning signal
controller, trained on SUMO-generated synthetic data through
domain randomization, outperform both the fixed-time baseline and
the IoT-actuated controller across multiple heterogeneous demand
scenarios?
● RQ3: Can the Synthetic Data Verification protocol — comprising
GEH statistics, MAPE, video-calibrated manual counts, statistical
analysis across 30 simulation runs, and face validity — constitute a
rigorous and replicable validation framework for traffic
microsimulation in data-scarce environments?
## 1.2.3 Specific Objectives
This specifically aims to achieve the following:
- To construct a topologically corrected road network of the
Banilad-Talamban corridor from OpenStreetMap data, calibrated
to local lane configurations.
- To model five heterogeneous vehicle classes (car, motorcycle,
Jeepney, bus, bicycle) with locally calibrated kinematic
parameters and JICA PCU (JICA Passenger Car Unit) - based
demand proportions.
- To implement an IoT-based Actuated Gap-Out traffic controller
using Python and TraCI as a Software-in-the-Loop system.
- To implement and train a PPO Reinforcement Learning agent
using the sumo-rl gymnasium environment and
stable-baselines3, with a reward function minimizing cumulative
vehicle delay and queue length.
## 3

- To evaluate all three algorithms across six demand scenarios
using five KPIs and five validation methods, producing a
statistically analyzable dataset.
1.3 Significance of the Study
This research is significant because it establishes that Intelligent
Transportation Systems development does not require expensive sensor
infrastructure to be rigorous. By combining SUMO microsimulation,
Python-based IoT emulation, and PPO reinforcement learning — all open-source
tools — the study creates a replicable, low-cost framework applicable to any
data-scarce corridor in developing cities.
The Commuting Public of Cebu City (Specifically Banilad-Talamban
Corridor). Improved Quality of Life and Reduced Travel Time. As the primary
users of the Banilad-Talamban corridor, commuters are the most affected by
current congestion. This study aims to optimize traffic signal timing dynamically. If
successful, this study will contribute to reduced waiting times at intersections,
faster commute times, and less exposure to roadside pollution. It directly
addresses the daily "bottleneck" frustration experienced by residents, students,
and workers in the area.
Local Government Units (Cebu City Transportation Office - CCTO).
Cost-Effective Policy Testing and Evidence-Based Decision Making.
Implementing real-world traffic experiments is expensive and risky (it can cause
worse traffic if it fails). This study provides a computational sandbox. The CCTO
can utilize this simulation framework to "stress-test" new traffic policies (e.g.,
"What if we make this intersection adaptive?") without spending millions on
sensors or risking public outrage from a failed real-world trial. It offers a low-cost
entry point into Smart City infrastructure.
Urban Planners and Traffic Engineers. A Framework for "Data-Scarce"
Environments. Most traffic engineering models require expensive, high-fidelity
data (perfect O-D matrices, extensive loop detector counts) that developing cities
## 4

often lack. By establishing a "Synthetic Data Verification" protocol, this study
provides engineers with a methodology to design and validate robust traffic
systems even when physical sensor data is missing or incomplete. It validates
the use of synthetic data as a reliable proxy for reality.
The Academic Community and Future Researchers. This study aims to
contribute a validated application of PPO reinforcement learning to Philippine
heterogeneous mixed traffic, supported by methodological precedent from
Taiwan's national transportation research program (Hwang et al., 2022; 2024;
## 2025).
1.4 Scope and Limitation
This study is strictly delimited to the computational modeling and
comparative evaluation of three traffic signal control algorithms within a virtual
SUMO environment representing the Banilad-Talamban corridor. The road
network is derived from OpenStreetMap data manually calibrated to current lane
configurations. Five heterogeneous vehicle types are modeled using JICA PCU
equivalents and locally informed kinematic parameters.
Field video data collected from two to three intersections is used
exclusively for model calibration and face validity purposes — it does not replace
the simulation, which remains necessary for the controlled comparative testing of
algorithms under conditions that cannot be observed in the field. The simulation
explicitly excludes extreme weather events, accidents, and major traffic
violations. The PPO RL agent is trained in a simulated environment and is not
deployed in a physical setting. All conclusions pertain to relative algorithmic
performance within the synthetic environment and are intended as a
proof-of-concept foundation for future physical pilot testing.

## 5

## CHAPTER 2
## REVIEW OF RELATED LITERATURE AND RELATED SYSTEMS
This chapter gives the initial related studies and systems done in the
previous researchers. This will also present that the research must be grounded
in established theory. This section synthesizes the relevant literature on traffic
flow theory, simulation paradigms, and intelligent transportation systems (ITS).
## The Traffic Simulation Paradigm
Traffic modeling is categorized into macroscopic, mesoscopic, and
microscopic levels. Macroscopic models treat traffic as a continuous fluid using
differential equations (Transportation Research Board, 2015). For research
focused on IoT control algorithms and individual vehicle behavior, microscopic
simulation is the mandatory choice (Lopez et al., 2018). Microscopic simulators
model individual agents using car-following and lane-changing models. For the
Cebu context, the standard Krauss model must be calibrated to reflect Philippine
traffic characteristics, including reduced minimum gaps and higher driver
imperfection parameters (Bajpai & Mathew, 2011; Erdmann, 2017).

Simulator Selection: SUMO
The choice of SUMO over VISSIM, NS-3, and OMNeT++ is justified on
four grounds: open-source availability, native OpenStreetMap import,
comprehensive heterogeneous vType support, and the TraCI Python interface for
IoT emulation (Lopez et al., 2018). Critically, Taiwan's Institute of Transportation
used both SUMO and VISSIM as parallel simulation platforms in all three phases
of their national AI signal control research program, validating both with GEH and
MAPE statistics, and found SUMO achieved acceptable calibration (GEH < 5.0,
MAPE < 10%) across morning peak, afternoon peak, and off-peak periods for
multiple field sites (Hwang et al., 2022).
The choice of simulator is a critical methodological decision. The research
materials highlight several options: VISSIM, Aimsun, SUMO, and NS-3.
## 6

## Table 1
Comparative Analysis of Traffic Simulators for Academic Research
Feature SUMO VISSIM NS-3 /
OMNeT
## ++
Relevance to
## Talamban
## Thesis
## Licensing
## Open
## Source
## (GPL)
## Commercial
(Expensive)
## Open
## Source
Open source is
crucial for
academic student
research; allows
code inspection
and modification
(Lopez et al.,
## 2018).

## Modeling
## Level
## Microscopic
(Space-Con
tinuous)
## Microscopic
(High
## Fidelity)
## Network
## Packet
## Level
SUMO focuses
on vehicle
movement, while
NS-3 focuses on
WiFi/5G signals.
For traffic flow
optimization,
SUMO is
superior (Franke
## & Sommer,
## 2023).

## Interfacing
TraCI
(Python/C+
## +)
## COM
## Interface
(Scripts)
## Native
## C++
TraCI is the
industry standard
for coupling
control logic with
simulation,
essential for the
"IoT" aspect
(Wegener et al.,
## 2008).

## Heterogeneity
High (XML
## Config)
High (GUI
## Config)
## Low
(Comms
focus)
SUMO allows
granular
definition of
vType (length,
accel, sigma) to
model Jeepneys
(Lopez et al.,
## 7

## 2018).

## Data Import
Native OSM
## Support
GIS Import Limited Direct import
from
OpenStreetMap
facilitates quick
creation of the
Cebu network
(Lopez et al.,
## 2018).


While NS-3 and OMNeT++ are powerful for simulating the communication
overhead (e.g., packet loss in V2V communication), they are overkill for the
current research focused on traffic signal optimization. The complexity of
integrating Veins (Vehicle Network Simulation) with SUMO often distracts from
the core traffic engineering problem (Franke & Sommer, 2023). Therefore, a
SUMO-centric approach using Python to emulate the IoT network (rather than
simulating the packets themselves) is the most strategic path for this research
(Hämäläinen, 2015).

Intelligent Transportation Systems (ITS) and IoT
The theoretical basis for the IoT component follows the standard ITS loop
of Perception, Transmission, Processing, and Action (Pande, 2022). In SUMO,
perception is modeled via inductionLoop (E1) and laneAreaDetector (E2)
elements. Processing is implemented in Python via TraCI. Traditional fixed-time
controllers serve as the baseline, while actuated controllers extend green time
based on vehicle presence — a well-established improvement for variable
demand environments (Tennessee DOT, 2016). The Software-in-the-Loop (SIL)
architecture used in this study mirrors approaches validated in real-world field
deployment by Hwang et al. (2022), who connected a Python-based RL agent to
SUMO via TraCI and subsequently deployed the trained model at physical
intersections in Tainan and Taipei.
## 8

Deep Reinforcement Learning for Traffic Signal Control
Deep Reinforcement Learning (DRL) for traffic signal control has
advanced significantly over the past decade. Early approaches used DQN for
discrete phase selection (Mnih et al., 2013). Actor-Critic methods — specifically
DDPG (Deep Deterministic Policy Gradient) and PPO (Proximal Policy
Optimization) — enabled continuous action spaces, allowing agents to output
exact green time durations rather than binary phase switches (Hwang et al.,
## 2022).
Taiwan's Institute of Transportation tested 13 different RL schemes across
single intersection and arterial scenarios, demonstrating that both DDPG and
PPO consistently improved traffic performance. PPO, as an Actor-Critic algorithm
using a clipped surrogate objective, reduces algorithm complexity and handles
high-dimensional state spaces more robustly than DDPG, which is sensitive to
hyperparameter tuning (Hwang et al., 2022). Field test results in Taipei showed
PPO-based RL reduced average signal stopping delay by approximately 15%
compared to fixed-time control during weekday off-peak and weekend evening
peak periods (Hwang et al., 2025).
Regarding sensor input requirements, Hwang et al. (2022) demonstrated
that simple vehicle counts, lane density, and queue lengths — equivalent to E1
and E2 SUMO detector outputs — performed comparably to high-resolution
trajectory data for training DRL agents. This finding directly validates the sensor
model of the current study and establishes that virtual induction loops are entirely
sufficient as DRL state inputs.
Heterogeneous Traffic Modeling in Developing Countries
Standard Western traffic models assume homogeneous vehicle streams
with consistent lane discipline. Philippine and Southeast Asian traffic is
characterized by mixed vehicle compositions, lateral drift, and high driver
imperfection (Bajpai & Mathew, 2011). Wang et al. (2022) demonstrated that
high-fidelity modeling of curbside driving behaviors — including informal stopping
## 9

— is critical for accurate lane utilization and throughput simulation in mixed-traffic
environments. Jayasinghe et al. (2023) established microsimulation as a critical
decision-support tool that must precede physical implementation in Global South
contexts, as demonstrated in Colombo, Sri Lanka.
Synthetic Data Verification in Data-Scarce Environments
The use of synthetic data for traffic algorithm validation is an established
practice in data-scarce research contexts. Zardosht et al. (2013) formalized
Synthetic Data Verification as a methodology for validating traffic algorithms
when reliable real-world datasets are unavailable. The GEH statistic (Geoffrey E.
Havers formula) is the industry-standard tool for comparing simulated flow
against historical observed flow, with GEH < 5.0 considered a good fit (ATAP,
n.d.; Hwang et al., 2022). MAPE supplements GEH by providing a normalized
percentage error measure. Sensitivity analysis across multiple demand scenarios
establishes robustness when ground truth is unavailable (Oh et al., 2003; Anuar
et al., 2023).
Critically, Taiwan's three-phase national research program demonstrated
that SUMO simulations calibrated with GEH and MAPE against survey data
could serve as the training environment for RL agents that were subsequently
deployed in real-world intersections with measurable performance improvements
(Hwang et al., 2022; 2024; 2025). This provides direct methodological precedent
for the current study's approach of using SUMO-generated synthetic data as the
RL training environment.
## Research Gap
No published study has applied PPO Deep Reinforcement Learning signal
control to a fully heterogeneous five-class Philippine mixed-traffic environment
and validated the approach through a multi-method Synthetic Data Verification
protocol in a data-scarce context. Existing Philippine traffic simulation studies
(Shih, 2015) predate modern DRL methods. Global DRL traffic studies (Hwang et
al., 2022; Pande, 2022) use homogeneous or low-heterogeneity traffic
## 10

environments. This study fills the gap by combining rigorous DRL methodology
with a heterogeneous Philippine traffic model, contributing a replicable framework
for developing-country heterogeneous traffic environments ITS research where
empirical data and physical sensor infrastructure are unavailable.
## 11

## CHAPTER 3
## TECHNICAL BACKGROUND
This chapter establishes the theoretical and technical foundation required
to construct a high-fidelity traffic microsimulation for the Banilad-Talamban
corridor. It details the computational tools, traffic flow models, and architectural
frameworks that enable the integration of IoT-based control logic within a virtual
environment. Given the research's focus on a data-scarce environment, this
section specifically highlights the software-in-the-loop (SIL) methodology used to
bridge transportation engineering and information technology.
Traffic Flow Theory. Microscopic simulation models individual vehicle agents
governed by car-following and lane-changing rules. The Krauss Model, default in
SUMO, is a stochastic variation of the Gipps collision-avoidance model that
calculates safe vehicle speed based on the gap to the leading vehicle, current
speed, and braking capabilities. For Cebu traffic, standard Western parameters
(minGap = 2.5m, sigma = 0.5) are calibrated to reflect local conditions (minGap
as low as 0.5m for motorcycles; sigma = 0.8–0.9 for Jeepneys and motorcycles),
consistent with guidance from Bajpai and Mathew (2011) and Erdmann (2017).
The model calculates the safe speed (
safe
) as follows:
## 푣
## (
safe
## )
## 푣= 푣푙(푡) +
## 푔(푡) −푣푙(푡)푟
## 푣
## 푏
## + 푟
## Where:
●  is the speed of the leading vehicle.
## 푣푙(푡)
●  is the gap to the leading vehicle.
## 푔(푡)
●  τ (tau) is the driver's reaction time.
Simulation of Urban Mobility (SUMO) Suite. The proposed research will utilize
Eclipse SUMO, an open-source, space-continuous microscopic traffic suite.
## 12

● Netconvert: A command-line tool used to import and convert road
networks from OpenStreetMap (OSM) into SUMO-compatible XML
formats.
● Netedit: A graphical network editor used to repair topological errors
common in Philippine map data, such as disconnected lanes or
misaligned junctions.
● Duarouter: A tool used to compute the shortest paths for vehicles based
on demand matrices and network topology.
● SUMO-GUI: A visual audit interface.
The simulator supports discrete simulation steps (0.1–1.0s), multiple
vehicle classes via vType XML configuration, and XML-based output for tripinfo,
inductionLoop, and laneAreaDetector data.
Python Traffic Control Interface (TraCI). TraCI will be used as a TCP
client-server architecture where SUMO acts as server and Python as controller.
The interface allows real-time querying of detector outputs
(traci.inductionloop.getLastStepVehicleNumber) and phase control commands
(traci.trafficlight.setPhase). For RL integration, the sumo-rl library wraps SUMO
as an OpenAI Gymnasium-compatible environment, enabling direct use of
stable-baselines3 RL algorithms including PPO.
PPO Reinforcement Learning Architecture. PPO (Proximal Policy
Optimization) is an Actor-Critic algorithm that uses a clipped surrogate objective
function to prevent destructively large policy updates. The clipping parameter
epsilon (typically 0.2) constrains the policy ratio r(theta) within [1-eps, 1+eps],
ensuring stable learning. PPO handles both discrete and continuous action
spaces, making it suitable for outputting continuous green time durations. The
architecture consists of an Actor network (policy: maps state to action) and a
Critic network (value function: estimates expected return). Training proceeds by
collecting trajectories in the SUMO environment, computing advantage
## 13

estimates, and updating both networks via gradient ascent on the clipped
objective. This architecture was validated by Hwang et al. (2022) and Hwang et
al. (2024) across multiple Taiwanese field sites.
Intelligent Transportation Systems (ITS) Architecture. The theoretical basis
for the proposed system follows the standard ITS loop of Perception,
Transmission, Processing, and Action.
● Perception (Virtual Sensors): Modeled using inductionLoop (E1)
elements that track vehicle counts and occupancy.
● Processing (Logic Layer): Implemented in Python, utilizing algorithms
such as Actuated Control (gap-out logic) or Fuzzy Logic to determine
optimal green time.
● Action (Actuators): The real-time adjustment of traffic light signal phases
within the SUMO tlLogic.
## Evaluation Metrics:
The GEH Statistic. To ensure the simulation is "calibrated to historical norms"
in a data-scarce environment, the GEH Statistic is employed. It is a modified
Chi-squared formula used to compare the simulated hourly flow ) against
## (푀
historical JICA data .
## (퐶)

## 퐺퐸퐻 =
## 2 (푀 − 퐶)
## 2
## 푀 + 퐶
A GEH value of less than 5.0 is considered a good calibration, indicating
that the synthetic demand generation aligns with the historical traffic profile of the
Banilad-Talamban corridor (Hwang et al., 2022; ATAP, n.d.).
MAPE (Mean Absolute Percentage Error) serves as the primary metric to prove
simulation is "real. MAPE < 10% = excellent fit for synthetic calibration
environments (Hwang et al., 2022). The MAPE formula is expressed as:
## 14


## 푀퐴푃퐸 =
## 100%
## 푛
## 푡=1
## 푛
## ∑
## 퐴
## 푡
## − 퐹
## 푡
## 퐴
## 푡
## |
## |
## |
## |
## |
## |
● The number of runs (in this study, 540).
● : The Actual (observed) value (e.g., real-world traffic counts or sensor
## 퐴
## 푡
data).
● : The Forecast (simulated) value produced.
## 퐹
## 푡
● Absolute Difference: By taking the absolute value, you ensure that
over-predictions and under-predictions don't cancel each other out.
The statistical comparison using paired t-tests or Wilcoxon signed-rank tests
functions as the inferential backbone of this study's 540-run dataset, providing
the statistical evidence that the simulation’s results are not due to random
chance. While MAPE measures the size of the error, these tests evaluate the
consistency and significance of the relationship between the model Forecast and
the real-world "Actual" data across 30 replications per scenario. By setting a
significance level of p < 0.05, this establishes a rigorous threshold to determine if
IoT-driven control logic creates a statistically meaningful improvement over
existing conditions or if it successfully mirrors the ground truth. In the context of
the Banilad–Talamban corridor, the paired t-test is utilized if the distribution of
traffic differences is normal, whereas the Wilcoxon signed-rank test is the
preferred, robust alternative for the non-parametric, "noisy" data typical of
heterogeneous traffic environments. Together, these tests ensure that
high-fidelity microsimulation is a reliable scientific tool rather than a stochastic
outlier.



## 15

## CHAPTER 4
## DESIGN AND METHODOLOGY
## 4.1 Methodological Architecture
The methodology follows an Evolutionary Prototyping model across four
phases: (I) Network Engineering, (II) Heterogeneous Traffic Modeling, (III)
Algorithm Implementation (Fixed-Time, Actuated, PPO RL), and (IV)
Multi-Method Validation and Statistical Analysis. The conceptual framework is a
Software-in-the-Loop (SIL) system mimicking a real-world ITS loop: Perception
(E1/E2 virtual sensors), Transmission (TraCI TCP socket), Processing (Python
controller or PPO agent), and Action (SUMO traffic light actuators).
4.1.1 Network Engineering: From OpenStreetMap to SUMO
The Banilad-Talamban corridor road network is extracted from
OpenStreetMap using the netconvert command-line tool. The resulting
net.xml is sanitized using Netedit to correct disconnected nodes,
misaligned geometries, and nominal lane counts that do not reflect
operational capacity. Lane counts are adjusted to operational values
based on field observation (e.g., lanes used as informal parking are
excluded from the drivable network).
## 4.1.2 Modeling Heterogeneous Traffic
Five vehicle type (vType) profiles are defined in the SUMO route file
(.rou.xml) based on the parameters in Table 2 of this document. Demand
proportions are scaled using JICA (2021) PCU data and calibrated against
video-based manual counts. The PUV class uses the SUMO Taxi Device
for stochastic mid-block stopping and uses busStop elements with defined
dwell times (30–60 seconds). Bicycles use the bicycle vClass with lane
sharing enabled on appropriate edges.

## 16

## Table 2
Proposed Vehicle Parameters for Talamban Simulation
## Param
eter
## Passe
nger
## Car
## Jeepne
y
## (PUV)
## Bus
## (PUV)
## Bicycle Motorc
ycle
## Theoretical
## Justification
length 4.5 m 6.0 m 10.0 m 1.8 m 2.2 m Reflects
physical
dimensions;
PUJs often
have
extended
chassis.
minGa
p
2.5 m 1.0 m 2.0 m 0.5 m 0.5 m Captures
the
aggressive
tailgating
behavior in
mixed traffic
(Erdmann,
## 2017).
accel 2.6
m/s²
## 1.2
m/s²
## 1.0
m/s²
## 1.5
m/s²
## 3.5
m/s²
PUJs are
often older
diesel
engines with
poor
acceleration
## ;
motorcycles
are agile.
decel 4.5
m/s²
## 3.0
m/s²
## 3.0
m/s²
## 3.0
m/s²
## 4.5
m/s²
## Reflects
varying
braking
maintenanc
e standards.
sigma 0.5 0.8 0.6 0.7 0.9 Driver
imperfection
## 17

## (0=perfect,
## 1=random).
## Higher
sigma
models
erratic
behavior
(German
## Aerospace
## Center
(DLR), n.d.).
vClass passen
ger
taxi /
bus
taxi /
bus
bicycle motorc
ycle
Allows for
future lane
restrictions
(e.g., bus
lanes).
## PCU
equiv.
## 1.0 2.0 2.5 0.25 0.5 JICA (2021)
PCU table
for
## Philippine
mixed traffic
## Stop
model
None SUMO
## Taxi
## Device
## (stocha
stic
mid-blo
ck
stops
every
## ~50m,
p=0.3)
busSto
p
elemen
ts with
defined
dwell
time
## (30–60
s)
None None DLR SUMO
## Taxi &
## Public
## Transport
docs
## Deman
d
share
## 45% 12% 5% 3% 35% Estimated
from JICA
## (2021)
corridor
composition
; adjustable
## 18

per scenario

The "Stop-Anywhere" Mechanism: Jeepneys do not adhere to fixed
bus stops. To model this, the thesis should utilize the SUMO Taxi Device
introduced in newer versions (v1.5+). By tagging Jeepneys with the taxi
device, they can be dispatched to pick up random "customers" generated
along the road edges. This simulates the dynamic stopping behavior
better than fixed bus stops (German Aerospace Center (DLR), n.d.).
Alternatively, one can define "virtual" bus stops every 50 meters and
assign a low probability of stopping to each, creating a stochastic stopping
model (German Aerospace Center (DLR), n.d.).
4.1.3 Data Collection: Video-Based Manual Count
Field video recording will be conducted at two to three intersections
along the corridor (prioritizing the USC Talamban gate and Cabangcalan
intersection). Recording covers three time windows per location: morning
peak (7:00–9:00 AM), midday off-peak (12:00–1:00 PM), and afternoon
peak (5:00–7:00 PM), with minimum 30-minute recordings per window.
Manual counts are extracted from video in 15-minute intervals, classifying
vehicles by type (car, motorcycle, Jeepney, bus, bicycle). This data serves
two purposes: (1) calibrating the demand-mix proportions in the simulation
(modal split validation), and (2) providing observed flow data for GEH and
MAPE calculation (V1 and V2 validation).
## 4.1.4 Synthetic Demand Generation
Using JICA (2021) historical profiles and video-calibrated modal
splits, synthetic demand matrices are generated for six scenarios (Table
3). The randomTrips.py script generates background traffic between
random network edges. Domain randomization — systematically varying
demand levels, vehicle compositions, and turning ratios across scenarios
## 19

— generates the diverse synthetic experience needed to train a robust
PPO agent (Hwang et al., 2022; Zardosht et al., 2013).
## Table 3
Scenario Design for Sensitivity Analysis
## Senari
o
## Deman
d Level
## Vehicle
## Mix
## Jeepne
y%
## Bus% Bicycle Purpose
## A Base
## (100%)
## ~1,500
veh/hr
## Standa
rd mix
## 12 5 3 Baseline
calibration;
## GEH +
## MAPE
check vs
## JICA
## B +20%
## Deman
d
## ~1,800
veh/hr
## Standa
rd mix
12 5 3 Light stress
— early
morning
peak
## C +50%
## Deman
d
## ~2,250
veh/hr
## Standa
rd mix
## 12 5 3 Heavy
stress — full
rush hour
simulation
## D Base
## (100%)
## High
## PUJ
penetr
ation
## 30 5 3 Heterogenei
ty stress —
## Jeepney-do
minant flow
## E Base
## (100%)
## Multi-m
odal
stress
12 15 8 Bus and
bicycle
stress —
tests new
vehicle
types
## 20

## F +50%
## Deman
d
## All-typ
e
saturati
on
## 20 10 5 Maximum
heterogene
ous
saturation
## — RL
robustness
test

Each of the 6 scenarios × 3 algorithms × 30 runs = 540 total
simulation runs. Statistical outputs form the dataset for paired t-tests.
## 4.2 Algorithmic Implementation
This section defines the core IT contribution: the software logic that
controls the traffic.
4.2.1 System Architecture: Software-in-the-Loop
The simulation setup mirrors a real-world IoT deployment.
● Virtual Sensors: Inductive loops placed 50 meters from the stop
line at critical intersections (e.g., the USC Talamban crossing).
These act as the "Perception" layer (German Aerospace Center
(DLR), n.d.). To extract this data into the simulation's output files,
the methodology follows the structure outlined in the grid simulation
examples (Bruno, 2019).

● Virtual Actuators: The traffic light logic (tlLogic) within SUMO
acts as the "Actuation" layer.
● The Controller (IoT Agent): A Python script running separately,
connected via TCP socket on port 8813 (TraCI default).


## 21

## Table 4
Three-Algorithm Comparative Framework
## Dimension Algorithm 1:
Fixed-Time
(Baseline)
## Algorithm 2:
IoT-Actuated
Gap-Out
## Algorithm 3:
## PPO
## Reinforcemen
t
## Source /
## Authority
## Description Pre-calculate
d fixed cycle
(90s: 40s NS
/ 40s EW /
10s amber).
No real-time
adaptation.
## Green
extension via
gap-out logic.
## Python
queries E1
detectors;
extends
green if
vehicles
present.
## PPO
Actor-Critic
agent trained
in SUMO-RL
environment.
## Learns
optimal phase
timing from
cumulative
reward signal.
Hwang et al.
## (2022, 2024,
## 2025); Pande
## (2022);
stable-baselin
es3
State inputs None
## (time-based
only)
Vehicle count
per detector
(E1 loop);
binary
presence
signal
Queue length
per lane,
vehicle count
per phase,
current
phase,
elapsed
phase time
Hwang et al.
## (2022):
low-res
sensor inputs
proven
sufficient for
## DRL
Action space None — static Discrete:
extend green
OR switch
phase
## Continuous:
phase
duration in
seconds
## (PPO
clip-ratio
objective)
Hwang et al.
## (2022)
## Reward
function
## N/A N/A R =
## −(cumulative
waiting time)
− λ(queue
length). λ=0.5
weighting
factor.
Hwang et al.
## (2024):
reward design
for
multi-objectiv
e RL
Training data N/A N/A SUMO
synthetic runs
Zardosht et
al. (2013)
## 22

## (domain
randomization
: 30 runs × 4
demand
scenarios =
120 episodes
minimum)
Python library SUMO tlLogic
## XML
TraCI +
custom
Python script
sumo-rl
## (gymnasium
env) +
stable-baselin
es3 PPO
Open source;
## Pande (2022)
## DQL-TSC
reference
implementatio
n
Why PPO
over DDPG
N/A N/A PPO: more
stable
training,
handles
high-dim
states,
simpler
implementatio
n.
## DDPG:
sensitive to
hyperparamet
ers, risk of
non-converge
nce in
## 1-month
window.
Hwang et al.
## (2022): 'both
DDPG and
## PPO
achieved
improvements
## ; PPO
reduces
algorithm
complexity'

4.2.2 Algorithm 1: Fixed-Time Baseline
A 90-second fixed cycle is implemented via SUMO tlLogic XML: 40
seconds green North-South, 40 seconds green East-West, 5 seconds
amber each direction. This represents the unoptimized state common in
Philippine intersections (Tennessee DOT, 2016). Outputs from this
baseline define the improvement benchmark for all KPIs.


## 23

4.2.3 Algorithm 2: IoT-Enabled Actuated Gap-Out
A Python script queries E1 induction loop detectors via TraCI every
0.5 simulation seconds. Gap-out logic: if the current phase is GREEN and
vehicle_count > 0, the green timer is reset (vehicles present, extend
green). If vehicle_count = 0 for duration > max_gap (configurable, default
3.0s), a phase switch is forced via traci.trafficlight.setPhase. If RED phase
queue length exceeds a configurable threshold, that phase is prioritized in
the next cycle. This emulates the Perception-Processing-Action loop of a
real IoT actuated controller.
4.2.4 Algorithm 3: PPO Reinforcement Learning Controller
The PPO agent will be implemented using the sumo-rl library
(Gymnasium environment wrapper for SUMO) and stable-baselines3
## PPO.
State space: [queue length per lane (4 values), vehicle count per
phase approach (4 values), current phase ID (1 value), elapsed phase
time (1 value)] = 10-dimensional state vector. Action space: continuous
green time duration in seconds (10–60 second range).
Reward function: R_t = -(sum of waiting times across all vehicles at
simulation step t) - 0.5 * (mean queue length). The negative sign ensures
reward maximization corresponds to delay minimization.
Training procedure: The agent will be trained for a minimum of
100,000 timesteps across Scenario A. After training convergence, the
trained policy will be evaluated — without further training — across all six
scenarios. This approach mirrors the methodology of Hwang et al. (2024),
who trained in one scenario and evaluated across multiple time periods
and locations.
Justification for PPO over DDPG: As documented by Hwang et al.
(2022), PPO reduces algorithm complexity, handles high-dimensional
## 24

states via a stochastic policy-only approach, and avoids the critic precision
variance problem that affects DDPG training stability. Within a constrained
implementation timeline, PPO is the lower-risk, better-supported choice
with equivalent or superior performance in traffic signal control
applications.
## 4.3 Concepts
The conceptual framework for this research is based on a
Software-In-The-Loop (SIL) architecture. It mimics a real-world Intelligent
Transportation Systems (ITS) loop consisting of four stages: Perception,
Transmission, Processing, and Action.
● Perception: Virtual induction loop sensors (E1) in the SUMO environment
detect vehicle counts and occupancy.
● Transmission: Data is sent via a TCP-based socket using the TraCI
protocol to an external Python-based agent.
● Processing: The Python agent executes the control logic (Actuated or
PPO Reinforcement Learning) to determine optimal green time.
● Action: The agent sends phase-change commands back to the SUMO
traffic light actuators to adjust flow in real-time.
4.4 Analysis and Design
This study employs an Object-Oriented approach to model the
heterogeneous traffic environment.
● Entities (Classes): Each vehicle is treated as an individual "agent" with
specific attributes defined in vType profiles, such as Passenger Car,
Jeepney (PUJ), Bus (PUB), Bicycles and Motorcycle.
● Behavioral Modeling: The design incorporates the Krauss
Car-Following Model to govern longitudinal movement and specific
parameters like minGap and sigma to model the aggressive "lateral
## 25

drift" and stochastic behavior typical of Cebu traffic.
● System Interface: The design utilizes TraCI as the primary interface to
bridge the simulation domain (SUMO) with the logic domain (Python).
## 4.5 Development Model
The research follows an Evolutionary Prototyping model (Floyd et al.,
1992), which is necessitated by the complex and dynamic nature of urban traffic
networks. This approach allows for the iterative refinement of simulation
components, ensuring that the integration of Intelligent Transport Systems (ITS)
and control logic is robustly validated through successive versions. The
development process is structured into four distinct iterative phases:
● Phase I: Network Prototype (Integration with OpenStreetMap): The initial
phase involves the creation of a high-fidelity road network for the
Banilad-Talamban corridor. This stage will utilize tools such as netconvert
and netedit to import and "sanitize" data from OpenStreetMap (OSM),
correcting topological errors like disconnected nodes or misaligned
geometries (Dedić & Vujić, 2024).
● Phase II: Traffic Prototype (Modeling Jeepneys): Following network
establishment, the next stage focuses on modeling the unique behavior of
local heterogeneous traffic, specifically the "Jeepney" class. Jeepneys are
represented using the SUMO "taxi device" to simulate the stochastic,
mid-block stopping patterns that define local traffic friction (Cardiel-Ortega
## & Serrato, 2024).
● Phase III: Control Prototype (Actuated Control Logic): This phase will
establish the "Software-In-The-Loop" (SIL) framework by developing and
testing Actuated Control (Gap-Out) logic. The prototype utilizes the Python
Traffic Control Interface (TraCI) to query virtual sensors and dynamically
adjust signal timings against a Fixed-Time baseline (Dedić & Vujić, 2024).
● Phase IV: PPO Reinforcement Learning Integration and Final Validation:
The final refinement integrates the trained PPO RL agent and executes
## 26

full sensitivity analysis across all six scenarios. This stage validates
algorithmic improvements through GEH, MAPE, statistical analysis, and
face validity audit.
## 4.6 Development Approach
A Top-Down development approach is utilized. The study begins by
defining the global corridor network (the "System") and then decomposes it into
individual intersections and specific vehicle behaviors (the "Modules"). The logic
is first established at the system-wide baseline level before implementing
granular, agent-based IoT control scripts.
## 4.7 Software Development Tools
The following tools are selected based on their Open Source availability,
which is crucial for academic research and code inspection:
- Front-End/Visualization: SUMO-GUI for real-time visual audits (Face
Validity) of traffic flow.
- Back-End/Simulation Engine: Eclipse SUMO, chosen for its microscopic
fidelity and native support for heterogeneous vehicle types.
- Programming Language: Python, used to write the control agent due to
its extensive libraries like stable-baselines3, sumo-rl for PPO
Reinforcement Learning implementation and its industry-standard
interface with TraCI.
- Data Tools: Netconvert (OSM import), Duarouter (pathfinding), and
Netedit (network repair)
## 4.8 Project Management
4.8.1 Schedule and Timeline
The project is divided into two distinct phases: the Proposal and
Documentation Phase (Phase 1) and the Implementation and
Dissemination Phase (Phase 2). This timeline follows an Evolutionary
## 27

Prototyping approach where the system is built and refined in successive
versions.
Phase 1: Proposal and Research Formulation (August – December
2025). This phase focuses on the theoretical grounding and the structural
design of the research framework.
● August – September 2025: Problem identification and literature
review of traffic flow theory and ITS paradigms.
● October 2025: Selection of the SUMO platform and TraCI interface
over alternatives like NS-3 based on academic strategic needs.
● November 2025: Identification of the "Synthetic Data Verification"
protocol to address the lack of physical sensor data in Cebu.
● December 2025: Finalization and presentation of the Thesis
Proposal document.
Phase 2: Implementation, Validation, and Presentation (January –
May 2026) This phase involves the iterative development of the simulation
and the public presentation of findings.
● January 2026: Network Prototype. Extraction of Banilad-Talamban
road data from OSM and topological repair using Netedit.
● February 2026: Traffic Prototype. Calibration of the Krauss model
and definition of heterogeneous vehicle types (Cars, Jeepneys,
Buses, Bicycles and Motorcycles).
● March 2026: Control Prototype. Implementation of the SIL
framework using Python and TraCI to develop the Actuated Control
logic.
● April 2026: Validation & Stress Testing. Running sensitivity analysis
(Scenario A-F) and calculating GEH statistics to verify relative
algorithmic improvements.
● May 2026: Conference Presentation. Drafting the final research
paper and presenting the results at a technical conference to share
## 28

the "Data-Scarce" validation methodology.
## 4.8.2 Responsibilities
As the lead researcher all modules—including Network
Engineering, Traffic Modeling, Algorithmic Development, and
Validation—fall under my primary responsibility.
● System Architect : Responsible for the Python-TraCI integration
and the development of the IoT control algorithms.
● Traffic Engineer: Responsible for network sanitization, Jeepney
behavioral modeling, and synthetic demand scaling.
● Data Analyst: Responsible for conducting sensitivity analysis, GEH
calculations, and visual audits of the simulation.
4.8.3 Budget and Cost Management
Total projected budget: PHP 120,000 over 6 months (or extended to
include conference), with detailed breakdown for accountability (See Table
## 5).
## Table 5
## Budget Projection
Category Cost (Php) Description
## Hardware
## Upgrades
20,000.00 Laptop RAM/SSD for intensive SUMO
runs; early procurement, usage logs.
Internet and
## Data
12,000.00 Broadband (PHP 2,000/mo x6) for
downloads/docs/cloud backups; leverage
USC WiFi.
## Presentation
and Printing
8,000.00 Thesis prints, posters, and etc.
## Conference
## Fees
50,000.00 Registration/submission to relevant
events.
Site 10,000.00 Talamban observations and others.
## 29

Visits/Travel
## Software/
## Tools
0.00 Open-source only (SUMO/Python).
## Contingencies
/Misc
10,000.00 Buffer for overruns (e.g., extra conf travel)
## TOTAL 120,000.00

4.9 Verification and Validation in Data-Scarce Environments
4.9.1 Verification and Validation
Validating a traffic microsimulation in a data-scarce environment
requires more than a single statistical measure. This study addresses this
challenge through a five-method Synthetic Data Verification protocol,
where each method targets a distinct dimension of model credibility.
The rationale for treating SUMO-generated synthetic data as a valid
experimental environment is grounded in established precedent. Sargent
(2013) distinguishes between absolute validity — replicating real-world
outputs precisely — and relative validity — producing internally consistent,
theoretically plausible behavior sufficient for comparative analysis. In
data-scarce contexts, relative validity is the appropriate standard (Oh et
al., 2003; Zardosht et al., 2013). This position is further supported by
Hwang et al. (2022; 2024; 2025), whose national research program
trained RL agents in SUMO and VISSIM environments calibrated against
survey data — not continuous sensor feeds — and subsequently deployed
those agents at physical intersections with measurable improvements of
2.5% to 15% over fixed-time control. This study applies the same
epistemological approach to the Banilad-Talamban context.
The five validation methods are as follows. First, the GEH statistic
compares simulated hourly flow volumes against JICA (2021) historical
data, with GEH < 5.0 as the acceptance threshold for good calibration
## 30

(ATAP, n.d.; Hwang et al., 2022). Second, MAPE measures the normalized
percentage deviation of simulated flow across all time windows, with
MAPE < 10% considered acceptable for synthetic calibration
environments (Hwang et al., 2022). Third, video-based manual count
calibration uses field recordings from two to three corridor intersections to
validate modal split proportions and provide an independent observed flow
dataset for GEH and MAPE calculation. Fourth, statistical analysis across
30 simulation runs per algorithm per scenario establishes algorithmic
robustness by producing distributions of KPI outcomes rather than
single-point results, enabling inferential comparison. Fifth, face validity
visual audit provides structured qualitative corroboration through expert
review of SUMO-GUI recordings against field video, administered via a
seven-item checklist instrument with a mean rating threshold of 3.5 or
above. These five methods are summarized in Table 6.
## Table 6
## Comprehensive Validation Framework
## # Validation
## Method
## What It Measures Acceptance
## Threshold
## Literature /
## Authority
## V1 GEH
## Statistic
Simulated hourly flow
(M) vs. JICA historical
flow (C). Formula:
## GEH =
sqrt(2(M-C)²/(M+C))
GEH < 5.0 = good
fit; GEH 5–10 =
investigate; GEH >
10 = unacceptable
Hwang et al.
## (2022);
## Australian
## ATAP
## Guidelines;
used by
## Taiwanese
researchers for
SUMO and
## VISSIM
calibration
## V2 MAPE
(Mean
## Absolute
## Percentag
e Error)
Percentage deviation
of simulated flow from
observed/historical
values across all time
windows. MAPE =
(1/n)Σ|A-F|/|A| × 100
## MAPE < 10% =
excellent; 10–20%
= acceptable for
synthetic
environments
Hwang et al.
## (2022) (SUMO
MAPE for
Tainan field);
Hwang et al.
## (2024)
## 31

V3 Video-Bas
ed Manual
## Count
## Calibratio
n
Observed vehicle
counts per class per
15-min interval (from
field video) vs.
simulated counts.
Validates demand
composition and
modal split.
Ratio of
observed:simulate
d vehicle class
proportions within
±15% per vehicle
type
Hwang et al.
## (2022) —
VISSIM vs
actual footage
comparison;
## Federal
## Highway
## Administration
microsimulatio
n guidelines
## V4 Statistical
## Comparis
on Across
## 30
## Simulation
## Runs
Mean, standard
deviation, and 95%
confidence intervals of
KPIs (waiting time,
queue length,
throughput, clearance
time) across 30 runs
per scenario using
different random
seeds.
PPO must
outperform
Fixed-Time in
mean KPI with p <
0.05 (paired t-test
or Wilcoxon
signed-rank test)
Anuar et al.
## (2023) —
sensitivity
analysis
methodology;
## Taiwanese
adviser
recommendatio
n for statistical
dataset
generation
from SUMO
## V5 Face
## Validity
(Visual
## Audit)
Qualitative expert/local
review of SUMO-GUI
recording. Does queue
form at USC Talamban
gate? Do Jeepneys
cause friction? Does
behavior look
realistic?
Panel agreement
that simulation
exhibits emergent
behaviors
consistent with
local knowledge.
Document with
annotated
screenshots.
## Federal
## Highway
## Administration
(n.d.); Oh et al.
## (2003);
Jayasinghe et
al. (2023)

## 4.9.2 Statistical Analysis
The study will execute 540 total simulation runs — 30 runs per
algorithm per scenario across three algorithms and six demand scenarios
(30 × 3 × 6 = 540) — using systematically varied random seeds via the
SUMO --seed parameter. This repeated-run design accounts for the
stochastic nature of the simulator and produces a dataset suitable for
inferential statistical comparison rather than single-point observation.
## 32

For each KPI, the mean and 95% confidence intervals are
computed across the 30 runs per combination. Paired t-tests are used to
compare PPO against Fixed-Time and PPO against Actuated control at a
significance threshold of p < 0.05, with the Wilcoxon signed-rank test
applied where normality assumptions are not met. This statistical design
follows Anuar et al. (2023) and directly addresses the validation
requirement for evidence beyond GEH alone.
## Table 7
Key Performance Indicators (KPIs) for Algorithm Evaluation
# KPI Name Definition / Formula SUMO Output
## Source
## Relevance
## K1 Average
## Vehicle
## Delay
## (AVD)


Mean waiting time per
vehicle per
intersection cycle
## (seconds). Primary
traffic efficiency
metric.
tripinfo output
## (duration -
routeLength/maxS
peed)
Core metric —
directly
answers
reviewer
question on
'time to
disperse traffic'
## K2 Queue
## Length
## (QL)
Mean maximum
queue length
(vehicles) per
approach per phase.
## E2
laneAreaDetector
(laneAreaDetector
output XML)
## Directly
observable;
validates
against video
manual counts
## K3 Throughp
ut (TP)
Total vehicles passing
intersection per
simulation hour.
E1 inductionLoop
vehicle counts per
step
Measures flow
efficiency
improvement
guidelines
## K4 Traffic
## Clearance
## Time
## (TCT)
Time (seconds) from
peak demand onset to
queue length = 0.
Answers 'how long to
disperse rush hour
traffic' per algorithm.
## E2
laneAreaDetector
jam detection +
custom Python
timer
Direct answer
to reviewer
demand on
dispersal
prediction
## K5 Stop
## Frequenc
y (SF)
Mean number of
complete stops per
vehicle per trip.
tripinfo output
(waitingCount)
Proxy for
emissions and
fuel
## 33

consumption;
addresses
environmental
significance


## 34

## BIBLIOGRAPHY
Anuar, K. A., Tuama, A., Sadek, A. W., & He, Q. (2023). Traffic safety sensitivity analysis
of parameters used for connected and autonomous vehicle calibration.
## Sustainability, 15(13), 9990. 10.3390/su15139990
Australian Transport Assessment and Planning (ATAP). (n.d.). Travel demand modelling:
- Model development. ATAP Guidelines. Retrieved November 25, 2025, from
https://www.atap.gov.au/tools-techniques/travel-demand-modelling/5-model-devel
opment
Bajpai, A., & Mathew, T. V. (2011). Development of an Interface between Signal
Controller and Traffic Simulator. In Proceedings of the 1st Conference of
Transportation Research Group of India (CTRG). Bangalore, India.
https://sumo.dlr.de/pdf/CTRG_Interface-SUMO.pdf
Cardiel-Ortega, L., & Serrato, M. (2024). Modeling and simulation of public transport
dynamics in urban environments. Journal of Traffic Engineering & Simulation.
Das, S., & Won, M. (2021). Deep Reinforcement Learning-Based Intelligent Adaptive
Cruise Control for Mixed Traffic Flow. IEEE Transactions on Intelligent
Transportation Systems, 23(11), 12151-12163. 10.1109/TITS.2021.3117565
Dedić, J., & Vujić, M. (2024). Evolutionary prototyping in intelligent transport systems:
Integration with OpenStreetMap. International Journal of Urban Mobility, 12(1),
## 45-58.
Dounis, A. I., Tiropanis, P., & Lefas, A. (2007). Fuzzy logic control for traffic signal
management in complex urban intersections. Engineering Applications of
## Artificial Intelligence, 20(3), 325-339. 10.1016/j.engappai.2006.06.010
Eclipse SUMO. (n.d.). netconvert. SUMO Documentation. Retrieved November 25,
2025, from https://sumo.dlr.de/docs/netconvert.html
## 35

Erdmann, J. (2017, July 30). Re: [sumo-user] Questions about Gap between two
vehicles and getLeader method. Eclipse Foundation. Retrieved 25 November,
2025, from https://www.eclipse.org/lists/sumo-user/msg00006.html
Federal Highway Administration. (n.d.). Traffic analysis toolbox volume III: Guidelines for
applying traffic microsimulation modeling software. U.S. Department of
Transportation. Retrieved November 25, 2025, from
https://highways.dot.gov/media/6916
Floyd, C., Keil-Slawik, R., Züllighoven, H., & Budde, R. (1992). Prototyping: An Approach
to Evolutionary System Development. Springer-Verlag. 038754352X
Franke, M., & Sommer, C. (2023, May 23). Simulating vehicular networks with ns-3.
Chair of Networked Systems Modeling.
https://www.cms-labs.org/teaching/theses/vanet-ns3/
German Aerospace Center (DLR). (n.d.). Change traffic lights state. SUMO
Documentation. Retrieved November 25, 2025, from
https://sumo.dlr.de/docs/TraCI/Change_Traffic_Lights_State.html
German Aerospace Center (DLR). (n.d.). Definition of vehicles, vehicle types, and
routes. SUMO Documentation. Retrieved 25 November, 2025, from
https://sumo.dlr.de/docs/Definition_of_Vehicles%2C_Vehicle_Types%2C_and_R
outes.html
German Aerospace Center (DLR). (n.d.). Inductive Loop Detectors (E1). SUMO
Documentation. Retrieved November 25, 2025, from
https://sumo.dlr.de/docs/Simulation/Output/Inductive_Loop_Detectors_(E1).html
German Aerospace Center (DLR). (n.d.). Public transport. SUMO Documentation.
Retrieved November 25, 2025, from
https://sumo.dlr.de/docs/Simulation/Public_Transport.html
## 36

German Aerospace Center (DLR). (n.d.). Taxi. SUMO Documentation. Retrieved
November 25, 2025, from https://sumo.dlr.de/docs/Simulation/Taxi.html
Gupta, R., Misra, S., Das, S., & Obaidat, M. S. (2021). LTE-Direct Communication for
Vehicle-to-Everything Interactions in Developing Areas. IEEE Transactions on
Vehicular Technology, 70(3), 2746-2755. 10.1109/TVT.2021.3061219
Hämäläinen, M. (2015). Scalability of ns-3 network simulator. University of Oulu.
http://jultika.oulu.fi/files/nbnfioulu-201502111072.pdf
Hwang, M. C., Wan, C. H., Huang, Y. H., Hsu, C. C., Hwu, J. S., Wu, T. L., & Chou, J. C.
(2022). Study of artificial intelligence and vehicle-to-everything traffic signal
control model in Taiwan (Report No. 112-030-5509). Institute of Transportation,
Ministry of Transportation and Communications, Taiwan.
https://www.iot.gov.tw/cp-71-255959-19ec0-1.html
Hwang, M. C., Wan, C. H., Huang, Y. H., Hsu, C. C., Hwu, J. S., Wu, T. L., & Chou, J. C.
(2024). Optimization and enhancement of AI reinforcement learning models for
traffic signal control (Report No. 113-ICB002). Institute of Transportation, Ministry
of Transportation and Communications, Taiwan.
Hwang, M. C., Wan, C. H., Huang, Y. H., Hsu, C. C., Hwu, J. S., Wu, T. L., & Chou, J. C.
(2025). AI reinforcement learning signal control for urban arterials and
interchange coordination (Report No. 114-ICB002). Institute of Transportation,
Ministry of Transportation and Communications, Taiwan.
Japan International Cooperation Agency. (2021). PROJECT FOR MASTERPLAN ON
## HIGH STANDARD HIGHWAY NETWORK DEVELOPMENT (PHASE 2) FINAL
REPORT. JICA報告書PDF版(JICA Report PDF). Retrieved October 8, 2025,
from https://openjicareport.jica.go.jp/pdf/12341616_01.pdf
## 37

Jayasinghe, A., Kalakumara, S. S., & Sano, K. (2023). Microscopic Traffic Simulation for
Decision-Support in Data-Scarce Environments: A Case Study of Colombo.
## Sustainability, 15(11), 9021. 10.3390/su15119021
Kara, K., & Özgövde, A. T. (2020). Edge Computing in Vehicular Networks for Rapid
Decision-Making. IEEE Communications Standards Magazine, 4(2), 32-38.
## 10.1109/MCOMSTD.001.1900034
Lopez, P. A., Behrisch, M., Bieker-Walz, L., Erdmann, J., Flötteröd, Y.-P., Hilbrich, R.,
## Lücken, L., Rummel, J., Wagner, P., & Wiessner, E. (2018). Microscopic Traffic
Simulation using SUMO. 2018 21st International Conference on Intelligent
Transportation Systems (ITSC), 2575-2582. 10.1109/ITSC.2018.8569938
Map features. (2025, July 21). OpenStreetMap Wiki. Retrieved October 15, 2025, from
https://wiki.openstreetmap.org/wiki/Map_features
Mecheva, T., Furnadzhiev, R., & Kakanakov, N. (2022). Modeling driver behavior in road
traffic simulation. Sensors, 22(24), 9801. https://doi.org/10.3390/s22249801
Mnih, V., Kavukcuoglu, K., & Silver, D. (2013). Playing Atari with deep reinforcement
learning. arXiv. https://arxiv.org/abs/1312.5602
Oh, C., Ritchie, S. G., & Jeng, S. T. (2003). Development of methodology to design
advanced traffic surveillance systems for traffic information based on
origin-destination. 82nd Annual Meeting of the Transportation Research Board.
https://www.researchgate.net/publication/245561669
OpenStreetMap Help. (2013, December 29). Unconnected roads. OpenStreetMap Help.
Retrieved November 25, 2025, from
https://help.openstreetmap.org/questions/29477/unconnected-roads
OpenStreetMap Wiki. (2025, September 27). OpenStreetMap Wiki. Philippines/Data
sources. Retrieved November 25, 2025, from
https://wiki.openstreetmap.org/wiki/Philippines/Data_sources
## 38

Pande, R. (2022, commit c880e4d, March 5). DQL-TSC: Adaptive traffic signal control
using deep reinforcement learning built using SUMO. GitHub. Retrieved
November 15, 2025, from https://github.com/RituPande/DQL-TSC
Rekha, K., & Singh, V. (2015). Intelligent traffic light control system using fuzzy logic.
International Journal of Computer Applications, 118(21). 10.5120/20857-3536
Shih, o. R. L. (2015, January). Urban Sprawl and Strip Development: The Case Study of
the Banilad- Talamban Corridor. ResearchGate.
https://www.researchgate.net/publication/313851755
Tennessee Department of Transportation. (2016, December). Traffic Design Manual:
Chapter 7 Traffic Signal Design – Operations and Coordination. TN.gov.
Retrieved November 25, 2025, from
https://www.tn.gov/content/dam/tn/tdot/documents/TDOT_Traffic_Design_Manual
_Chapter_07_Dec2016.pdf
Transportation Research Board. (2015, May). Traffic and Transportation Simulation:
Looking Back and Looking Ahead. In E-C195. Transportation Research Board.
Retrieved October 20, 2025, from
https://onlinepubs.trb.org/onlinepubs/circulars/ec195.pdf
Wang, Q., Li, H., Fu, R., Guo, Y., & Xu, C. (2022). High-Fidelity Modeling of Curbside
Driving Behavior and Lane Utilization. Transportation Research Record, 2676(5),
## 567-580. 10.1177/03611981211066444
Wang, Q., Severino, J., Ugirumurera, J., & Phillips, C. (2022). High-Fidelity Modeling of
Curbside Driving Behavior in SUMO: Preprint [(Report No.
NREL/CP-2C00-80870)]. National Renewable Energy Laboratory. Retrieved
September 25, 2025, from https://docs.nrel.gov/docs/fy23osti/80870.pdf
Wegener, A., Piórkowski, M., Raya, M., Hellbrück, H., Fischer, S., & Hubaux, J.-P. (2008,
April 14). TraCI: an interface for coupling road traffic and network simulators. In
## 39

CNS '08: Proceedings of the 11th communications and networking simulation
symposium (pp. 155–163). Association for Computing Machinery.
## 10.1145/1400713.1400740
Zardosht, M., Sharma, S., & Bullock, B. S. (2013). Synthetic Data Verification for Traffic
Algorithm Validation. Journal of Transportation Engineering, 139(6), 588-596.
## 10.1061/(ASCE)TE.1943-5436.0000539







## 40

## APPENDICES





## 41

## CURRICULUM VITAE
## CONTACT INFORMATION
## Full Name: Gran G. Sabandal
## Current Address: 747-2 Mt View Kalubihan, Brgy. Talamban,
## Cebu City, Cebu 6000
## Cellphone Number: 09295100524
Email Address: ggsabandal@usc.edu.ph

## PERSONAL INFORMATION
Date of Birth: 31 July 1989
## Age: 36
Citizenship/Nationality: Filipino
## Gender: Male
## Marital Status: Single
## Language Proficiency: Cebuano, Filipino, English

## EDUCATIONAL BACKGROUND
## ● Education Level
- Master of Science in Information Technology (ongoing)
University of San Carlos
- Bachelor of Science in Information Technology (2005 - 2009)
Cebu Institute of Technology - University
## 3. High School (2002 - 2005)
## Toledo City Science High School
## 4. Elementary (1996 - 2001)
Gen. P. del Rosario Elementary School (2001 - 2002)
## Andres Soriano Memorial School - De La Salle (1996 - 2001)
● Certification and Accreditation
- NC II - Computer Hardware Servicing (2012)
- NC IV - Programming (2011)
- TESDA Accessor and Trainors Methodology (2011)
- Philippine IT General Certification (2013)

## STRENGTH/TRAIT & SKILLS
## Hardworking

## CAREER OBJECTIVE
Passionate and dedicated tertiary educator with over 15 years of experience in the academe.
Looking for an opportunity to contribute my deep knowledge of Computing to a progressive
institution, while actively pursuing professional development opportunities to align with modern
educational standards and contribute to student success.

## REFERENCES
Angie M. Ceniza - Canillo, Ph.D.
Chair, DCISM
University of San Carlos
(032) 23 0100 loc. 158
## 42