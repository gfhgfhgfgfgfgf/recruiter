-- Hussars Recruiter v2 - reset bazy po pierwszej turze testowej
-- WAŻNE: przed uruchomieniem zrób kopię obecnej bazy hussars_recruiter.
-- Skrypt usuwa historię poprzedniej kampanii i zostawia wyłącznie trwałe wykluczenia.
USE `hussars_recruiter`;

CREATE TABLE IF NOT EXISTS `recruitment_exclusions` (
  `player_id` BIGINT UNSIGNED NOT NULL PRIMARY KEY,
  `last_nick` VARCHAR(100) NOT NULL DEFAULT '',
  `reason` VARCHAR(64) NOT NULL,
  `note` VARCHAR(255) NULL,
  `created_at` DATETIME NOT NULL,
  `updated_at` DATETIME NOT NULL,
  INDEX `idx_exclusion_reason` (`reason`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE `recruitment_contacts` ADD COLUMN IF NOT EXISTS `score_raw` VARCHAR(128) NULL;
ALTER TABLE `recruitment_contacts` ADD COLUMN IF NOT EXISTS `ranked_score` INT NULL;
ALTER TABLE `recruitment_contacts` ADD COLUMN IF NOT EXISTS `ranked_wins` INT NULL;
ALTER TABLE `recruitment_contacts` ADD COLUMN IF NOT EXISTS `ranked_games` INT NULL;
ALTER TABLE `recruitment_contacts` ADD COLUMN IF NOT EXISTS `overall_score` INT NULL;
ALTER TABLE `recruitment_contacts` ADD COLUMN IF NOT EXISTS `overall_wins` INT NULL;
ALTER TABLE `recruitment_contacts` ADD COLUMN IF NOT EXISTS `overall_losses` INT NULL;
ALTER TABLE `recruitment_contacts` ADD COLUMN IF NOT EXISTS `player_segment` VARCHAR(24) NOT NULL DEFAULT 'unknown';

START TRANSACTION;
DELETE FROM `recruitment_messages`;
DELETE FROM `recruitment_contacts`;
DELETE FROM `recruitment_exclusions`;

INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (345913,'[AGC]Drift',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (381011,'20sm',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (336998,'Hahaha',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (376023,'MaSo',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (347035,'AlexandroUA',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (347822,'OlegKozaK',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (122983,'TuRoK',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (85845,'Anksunamoon',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (390334,'Vladysa',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (351522,'Snoww',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (378220,'gertruuuda',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (221977,'Dedektif',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (182291,'-LID-',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (188086,'sugresden',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (264144,'Lessy',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');
INSERT INTO `recruitment_contacts` (`player_id`,`last_nick`,`last_status`,`status`,`do_not_contact`,`first_seen_at`,`last_seen_at`,`first_contacted_at`,`last_contacted_at`,`contact_count`,`last_incoming_at`,`last_outgoing_at`,`conversation_summary`,`created_at`,`updated_at`,`score_raw`,`ranked_score`,`ranked_wins`,`ranked_games`,`player_segment`) VALUES (156427,'Zygmunt3WazaPL',1,'do_not_contact',1,NOW(),NOW(),NULL,NULL,0,NULL,NULL,'Zachowano po pierwszej turze: stanowcza odmowa.',NOW(),NOW(),NULL,NULL,NULL,NULL,'unknown');

INSERT INTO `recruitment_exclusions` (`player_id`,`last_nick`,`reason`,`note`,`created_at`,`updated_at`) VALUES
(42237,'EMEMCZXCHM','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(351106,'PiFko','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(377476,'[WhoT]ololowe4ka','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(51543,'ifcosmin','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(273325,'[WhoT]AdskayaPulya','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(346132,'[7K]Kefir','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(93644,'MAKEgamenotwar','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(1488,'WDU_ukr','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(172789,'[KGR]Star','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(328852,'Sarakuzer','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(294643,'Kalter','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(275910,'TFRJGMWZAQ','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(393704,'[AGC]ALEXVINN','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(395365,'Avenger','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(187153,'ded-danda','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(380079,'DUDHXDEXQH','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(255134,'kacprio','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(70057,'Ihor','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(313159,'VAL_Y','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(313264,'Husarz','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(6444,'[KGR]CATWEAZEL','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(266155,'[+ATZ+]Snow','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(349712,'KhersonUkraine','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(131878,'Art4','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(412,'madeomadeo','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(344941,'Mudreischyi','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(393494,'DAVBIL','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(305567,'[-ROSEN-]Konyaka','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(366801,'KBVQILWKHP','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(407572,'Aowe','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(399174,'Apostle','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(291153,'Cygan','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(374182,'Taller','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(295166,'M_E_D_A_L_I_S_T','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(323856,'Viktor Net','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(298398,'BanderaFreikorps','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(351111,'QBYZQNIFXT','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(129814,'DTPUZFSVEM','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(403954,'_Sirko_','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(366345,'[7k]Ser_Polski','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(363466,'Prygoda','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(396783,'UEVJVTXWPF','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(300403,'ROGMRJQTXK','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(345231,'doctor','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(361321,'[HMR]Belmondo','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(384445,'[-CPS-]Fantik','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(192236,'[WhoT]Vadim','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(369662,'JZWSEXZURG','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(355520,'tumbayumba','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(320864,'otecpavlo','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(406826,'TYDEWJKSOQ','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(329036,'Raider','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(313803,'Daronir','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(401694,'XQTUPCTHBN','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(164873,'[7K]Nikto2.0','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(348530,'Witek','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(8531,'Spachix','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(175446,'Slawendero','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(329411,'[-ICL-]Serge','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(13331,'--Artemida--','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(321263,'RobyS','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(8330,'[-H-]Warren','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(397204,'OESXKKEUNN','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(400259,'Player 1','already_in_hussars','Gracz jest już w systemie Hussars',NOW(),NOW()),
(345913,'[AGC]Drift','declined_previous_test','no',NOW(),NOW()),
(381011,'20sm','declined_previous_test','hostile refusal / complaint',NOW(),NOW()),
(336998,'Hahaha','declined_previous_test','FUCK OFF YOU CLOWN',NOW(),NOW()),
(376023,'MaSo','declined_previous_test','hah no',NOW(),NOW()),
(347035,'AlexandroUA','declined_previous_test','ЙДИ НАХ ПЕС',NOW(),NOW()),
(347822,'OlegKozaK','declined_previous_test','іди нахуй',NOW(),NOW()),
(122983,'TuRoK','declined_previous_test','explicitly not interested',NOW(),NOW()),
(85845,'Anksunamoon','declined_previous_test','hostile refusal',NOW(),NOW()),
(390334,'Vladysa','declined_previous_test','hostile response',NOW(),NOW()),
(351522,'Snoww','declined_previous_test','hostile response',NOW(),NOW()),
(378220,'gertruuuda','declined_previous_test','не',NOW(),NOW()),
(221977,'Dedektif','declined_previous_test','no thx',NOW(),NOW()),
(182291,'-LID-','declined_previous_test','explicit distrust and rejection',NOW(),NOW()),
(188086,'sugresden','declined_previous_test','explicit hostile refusal',NOW(),NOW()),
(264144,'Lessy','declined_previous_test','spierdalaj',NOW(),NOW()),
(156427,'Zygmunt3WazaPL','declined_previous_test','hostile refusal',NOW(),NOW());

COMMIT;
ALTER TABLE `recruitment_messages` AUTO_INCREMENT = 1;

-- Kontrola po resecie: oczekiwane 16 kontaktów DNC, 0 wiadomości, 80 wykluczeń.
SELECT COUNT(*) AS contacts_after_reset FROM `recruitment_contacts`;
SELECT COUNT(*) AS messages_after_reset FROM `recruitment_messages`;
SELECT reason, COUNT(*) AS total FROM `recruitment_exclusions` GROUP BY reason ORDER BY reason;
