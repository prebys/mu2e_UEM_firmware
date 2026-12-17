-- Compile this simulation-only clock buffer into the unisim library.
library ieee;
use ieee.std_logic_1164.all;

package vcomponents is
  component bufg is
    port (i : in std_logic; o : out std_logic);
  end component;
end package;

library ieee;
use ieee.std_logic_1164.all;

entity bufg is
  port (i : in std_logic; o : out std_logic);
end entity;

architecture ideal of bufg is
begin
  o <= i;
end architecture;
