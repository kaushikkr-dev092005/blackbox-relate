CREATE RANGE INDEX `trace_event_ekey` FOR (n:`Event`) ON (n.`ekey`);
CREATE RANGE INDEX `trace_event_run` FOR (n:`Event`) ON (n.`run`);
CREATE CONSTRAINT `trace_agent_id` FOR (n:`Agent`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `trace_event_id` FOR (n:`Event`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `trace_file_id` FOR (n:`File`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `trace_fileversion_id` FOR (n:`FileVersion`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `trace_loop_id` FOR (n:`Loop`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `trace_run_id` FOR (n:`Run`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `trace_test_id` FOR (n:`Test`) REQUIRE (n.`id`) IS UNIQUE;
